"""Disposable loopback-only FC04 wire fixture, never a real PLC."""
from pathlib import Path
import socketserver
import struct
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge_component"))
from sensor_sources.modbus_tcp import ModbusTcpSource, Register


def exact(sock, count):
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


class Fixture(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.lock = threading.Lock()
        self.mode = "normal"
        self.words = (2400, 65526)
        self.requests = []
        self.connections = 0

    def change(self, mode, words=None):
        with self.lock:
            self.mode = mode
            if words is not None:
                self.words = words


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        with self.server.lock:
            self.server.connections += 1
        self.request.settimeout(3)
        try:
            while True:
                header = exact(self.request, 7)
                if header is None:
                    return
                transaction, protocol, length, device = struct.unpack(">HHHB", header)
                if protocol != 0 or length != 6:
                    raise AssertionError("unexpected request header")
                pdu = exact(self.request, length - 1)
                if pdu is None:
                    return
                function, address, count = struct.unpack(">BHH", pdu)
                with self.server.lock:
                    self.server.requests.append((function, address, count, device))
                    mode, words = self.server.mode, self.server.words
                if (function, address, count, device) != (4, 10, 2, 7):
                    response = bytes((function | 128, 2))
                elif mode == "close":
                    return
                elif mode == "exception":
                    response = bytes((132, 2))
                elif mode == "short":
                    response = struct.pack(">BBH", 4, 2, words[0])
                else:
                    response = struct.pack(">BBHH", 4, 4, *words)
                self.request.sendall(struct.pack(">HHHB", transaction, 0, len(response)+1, device) + response)
        except (OSError, TimeoutError):
            return


def wait_for(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition timed out")


def run():
    with Fixture() as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        source = ModbusTcpSource(
            [Register("voltage", 0, scale=0.01), Register("temperature", 1, True, 0.1)],
            address=10, count=2, device_id=7, port=server.server_address[1],
            interval=0.08, io_timeout=0.3,
        )
        try:
            source.start()
            assert source.read(2) == {"voltage": 24, "temperature": -1}
            token = source.continuity_token
            print("PASS real FC04 framing, device addressing and signed scaling", flush=True)
            for mode, words, expected in (
                ("exception", (2500, 20), {"voltage":25, "temperature":2}),
                ("short", (2600, 30), {"voltage":26, "temperature":3}),
                ("close", (2700, 40), {"voltage":27, "temperature":4}),
            ):
                with server.lock:
                    before = len(server.requests)
                server.change(mode)
                wait_for(lambda: len(server.requests) >= before + 2)
                assert source.read(0.3) is None, f"{mode} returned a reading"
                server.change("normal", words)
                assert source.read(3) == expected
                assert source.continuity_token != token
                token = source.continuity_token
                print(f"PASS {mode} rejection, reconnect and continuity reset", flush=True)
            with server.lock:
                assert server.connections >= 4
                assert server.requests and set(server.requests) == {(4, 10, 2, 7)}
            source.stop()
            source.stop()
            assert source.read(0) is None
            print("PASS read-only wire trace and idempotent shutdown", flush=True)
        finally:
            source.stop()
            server.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    run()
