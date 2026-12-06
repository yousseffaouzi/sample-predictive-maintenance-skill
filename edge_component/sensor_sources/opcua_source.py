"""Optional, read-only local OPC UA Value attribute acquisition."""
import asyncio
import logging
import math
import re
import threading
import time

from sensor_sources.base import SensorSource

logger = logging.getLogger(__name__)


def decode_values(values, names):
    """Reject an entire snapshot on any bad quality or nonnumeric scalar."""
    if len(values) != len(names):
        raise ValueError("unexpected OPC UA response count")
    reading = {}
    for name, dv in zip(names, values):
        if dv.StatusCode is None or not dv.StatusCode.is_good():
            raise ValueError("OPC UA value is not Good quality")
        value = dv.Value.Value if dv.Value is not None else None
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("OPC UA value is not a finite numeric scalar")
        reading[name] = value
    return reading


class OpcuaSource(SensorSource):
    """Poll one explicit node map in one local OPC UA session.

    No browsing, writes, method calls or subscriptions. Transport errors,
    non-Good snapshots, stale readings and overwritten data break continuity.
    """
    def __init__(self, nodes, *, endpoint="opc.tcp://127.0.0.1:4840/pdm/",
                 interval=1.0, io_timeout=2.0):
        match = re.fullmatch(r"opc\.tcp://127\.0\.0\.1:([1-9][0-9]{0,4})(/[A-Za-z0-9_/-]*)?", endpoint) if isinstance(endpoint, str) else None
        if not match or int(match.group(1)) > 65535:
            raise ValueError("explicit IPv4 loopback OPC UA endpoint required")
        if not isinstance(nodes, dict) or not 1 <= len(nodes) <= 125:
            raise ValueError("provide 1 to 125 explicit feature/node mappings")
        for name, node in nodes.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(node, str):
                raise ValueError("invalid node mapping")
            m = re.fullmatch(r"ns=([1-9][0-9]{0,4});([is])=(.+)", node)
            if not m or int(m.group(1)) > 65535 or len(node) > 1024:
                raise ValueError("explicit nonzero namespace and numeric/string node ID required")
            if m.group(2) == "i" and (not re.fullmatch(r"0|[1-9][0-9]{0,9}", m.group(3))
                                      or int(m.group(3)) > 4294967295):
                raise ValueError("invalid numeric node ID")
        if len(set(nodes.values())) != len(nodes):
            raise ValueError("duplicate node ID")
        for value in (interval, io_timeout):
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 60:
                raise ValueError("interval and timeout must be in (0, 60] seconds")
        self.nodes = dict(nodes)
        self.endpoint, self.interval, self.io_timeout = endpoint, interval, io_timeout
        self._condition = threading.Condition()
        self._halt = threading.Event()
        self._thread = None
        self._pending = None
        self._epoch = 0
        self._delivered = None
        self._started = False
        self._failure = None

    @property
    def name(self):
        return "opcua"

    @property
    def continuity_token(self):
        with self._condition:
            return self._delivered

    def _new_client(self):
        try:
            from asyncua import Client
        except ImportError as exc:
            raise RuntimeError("install optional asyncua==1.1.8") from exc
        return Client(self.endpoint, timeout=self.io_timeout)

    def _break_locked(self):
        self._pending = None
        self._epoch += 1
        self._condition.notify_all()

    async def _dispose(self, client):
        try:
            await asyncio.wait_for(client.disconnect(), self.io_timeout)
        except Exception:
            # Force local socket cleanup if graceful session teardown fails.
            client.disconnect_socket()

    async def _poll(self):
        client = None
        try:
            while not self._halt.is_set():
                try:
                    if client is None:
                        client = self._new_client()
                        await asyncio.wait_for(client.connect(), self.io_timeout)
                        mapped = [client.get_node(node) for node in self.nodes.values()]
                        with self._condition:
                            self._started = True
                            self._condition.notify_all()
                    values = await asyncio.wait_for(client.read_attributes(mapped), self.io_timeout)
                    reading = decode_values(values, self.nodes)
                except Exception as exc:
                    with self._condition:
                        self._break_locked()
                        initial = not self._started
                        if initial:
                            self._failure = exc
                            self._condition.notify_all()
                    if client is not None:
                        old, client = client, None
                        await self._dispose(old)
                    if initial:
                        return
                    logger.warning("OPC UA poll rejected: %s", exc)
                else:
                    with self._condition:
                        if not self._halt.is_set():
                            if self._pending is not None:
                                self._break_locked()
                            self._pending = (reading, time.monotonic(), self._epoch)
                            self._condition.notify_all()
                end = time.monotonic() + self.interval
                while not self._halt.is_set() and time.monotonic() < end:
                    await asyncio.sleep(min(0.05, max(0, end - time.monotonic())))
        finally:
            if client is not None:
                await self._dispose(client)

    def _worker(self):
        try:
            asyncio.run(self._poll())
        except Exception as exc:
            with self._condition:
                self._failure = exc
                self._condition.notify_all()
        finally:
            with self._condition:
                self._break_locked()

    def start(self):
        with self._condition:
            if self._thread is not None:
                raise RuntimeError("source already started")
            self._halt.clear()
            self._started = False
            self._failure = None
            self._break_locked()
            self._thread = threading.Thread(target=self._worker, daemon=True)
            self._thread.start()
            self._condition.wait_for(lambda: self._started or self._failure is not None,
                                     timeout=self.io_timeout + 1)
            success = self._started and self._failure is None
            error = self._failure
        if not success:
            self.stop()
            raise RuntimeError("OPC UA startup failed") from error

    def read(self, timeout):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("invalid read timeout")
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._thread is not None and not self._halt.is_set() and self._failure is None:
                if self._pending is not None:
                    reading, received, epoch = self._pending
                    self._pending = None
                    if time.monotonic() - received <= self.interval + self.io_timeout:
                        self._delivered = epoch
                        return reading
                    self._break_locked()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._break_locked()
                    return None
                self._condition.wait(remaining)
            return None

    def stop(self):
        with self._condition:
            thread = self._thread
            self._halt.set()
            self._break_locked()
        if thread is not None:
            thread.join(timeout=2 * self.io_timeout + 2)
            if thread.is_alive():
                raise RuntimeError("OPC UA worker did not stop within I/O bound")
            with self._condition:
                if self._thread is thread:
                    self._thread = None
