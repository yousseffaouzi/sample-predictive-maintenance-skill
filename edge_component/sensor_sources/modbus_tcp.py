"""Read-only, loopback-only Modbus TCP input register acquisition example."""
import logging
import math
import threading
import time
from dataclasses import dataclass

from sensor_sources.base import SensorSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Register:
    name: str
    offset: int
    signed: bool = False
    scale: float = 1.0
    bias: float = 0.0

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("feature name required")
        if type(self.offset) is not int or not 0 <= self.offset < 125:
            raise ValueError("invalid register offset")
        if type(self.signed) is not bool:
            raise ValueError("signed must be boolean")
        for value in (self.scale, self.bias):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("scale and bias must be finite numbers")
        if self.scale == 0:
            raise ValueError("scale must be nonzero")


def decode_registers(words, registers, count):
    if not isinstance(words, (list, tuple)) or len(words) != count:
        raise ValueError("unexpected register count")
    if any(type(word) is not int or not 0 <= word <= 65535 for word in words):
        raise ValueError("invalid 16-bit register")
    reading = {}
    for field in registers:
        word = words[field.offset]
        if field.signed and word >= 32768:
            word -= 65536
        value = word * field.scale + field.bias
        if not math.isfinite(value):
            raise ValueError("nonfinite decoded register")
        reading[field.name] = value
    return reading


class ModbusTcpSource(SensorSource):
    """Poll one contiguous FC04 block on one local device in a worker thread.

    Single latest-value mailbox, no writes, no automatic address discovery.
    Timeout, rejected responses and overwritten readings break continuity.
    """

    def __init__(self, registers, *, address=0, count=1, device_id=1,
                 host="127.0.0.1", port=1502, interval=1.0, io_timeout=1.0):
        if host != "127.0.0.1":
            raise ValueError("only IPv4 loopback is supported")
        for value, low, high in ((address, 0, 65535), (count, 1, 125),
                                 (device_id, 1, 247), (port, 1, 65535)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("invalid Modbus address, count, device or port")
        if address + count > 65536:
            raise ValueError("register block exceeds address space")
        fields = tuple(registers)
        if (not fields or any(not isinstance(f, Register) or f.offset >= count for f in fields)
                or len({f.name for f in fields}) != len(fields)
                or len({f.offset for f in fields}) != len(fields)):
            raise ValueError("invalid or duplicate register mapping")
        for value in (interval, io_timeout):
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 60:
                raise ValueError("interval and timeout must be in (0, 60] seconds")
        self.registers, self.address, self.count = fields, address, count
        self.device_id, self.host, self.port = device_id, host, port
        self.interval, self.io_timeout = interval, io_timeout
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
        return "modbus-tcp"

    @property
    def continuity_token(self):
        with self._condition:
            return self._delivered

    def _new_client(self):
        try:
            from pymodbus.client import ModbusTcpClient
        except ImportError as exc:
            raise RuntimeError("install optional pymodbus==3.11.4") from exc
        return ModbusTcpClient(self.host, port=self.port, timeout=self.io_timeout, retries=0)

    def _break_locked(self):
        self._pending = None
        self._epoch += 1
        self._condition.notify_all()

    def _worker(self, client):
        try:
            if not client.connect():
                raise ConnectionError("initial Modbus connection failed")
            with self._condition:
                self._started = True
                self._condition.notify_all()
            while not self._halt.is_set():
                try:
                    if not client.connected and not client.connect():
                        raise ConnectionError("Modbus reconnect failed")
                    reply = client.read_input_registers(
                        self.address, count=self.count, device_id=self.device_id)
                    if reply.isError():
                        raise ValueError("Modbus exception response")
                    reading = decode_registers(reply.registers, self.registers, self.count)
                except Exception as exc:
                    logger.warning("Modbus poll rejected: %s", exc)
                    client.close()
                    with self._condition:
                        self._break_locked()
                else:
                    with self._condition:
                        if not self._halt.is_set():
                            if self._pending is not None:
                                self._break_locked()
                            self._pending = (reading, time.monotonic(), self._epoch)
                            self._condition.notify_all()
                self._halt.wait(self.interval)
        except Exception as exc:
            with self._condition:
                self._failure = exc
                self._condition.notify_all()
        finally:
            try:
                client.close()
            finally:
                with self._condition:
                    self._break_locked()
                    self._condition.notify_all()

    def start(self):
        with self._condition:
            if self._thread is not None:
                raise RuntimeError("source already started")
            client = self._new_client()
            self._halt.clear()
            self._started = False
            self._failure = None
            self._break_locked()
            self._thread = threading.Thread(target=self._worker, args=(client,), daemon=True)
            self._thread.start()
            self._condition.wait_for(lambda: self._started or self._failure is not None,
                                     timeout=self.io_timeout + 1)
            success = self._started and self._failure is None
            error = self._failure
        if not success:
            self.stop()
            raise RuntimeError("Modbus startup failed") from error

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
                raise RuntimeError("Modbus worker did not stop within I/O bound")
            with self._condition:
                if self._thread is thread:
                    self._thread = None
