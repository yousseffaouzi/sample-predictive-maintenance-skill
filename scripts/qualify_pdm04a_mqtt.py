"""Real loopback Mosquitto qualification of the immutable PDM-04A candidate."""
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge_component"))
from sensor_sources.mqtt_source import MqttSensorSource


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition did not become true before deadline")


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def run():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    broker = None
    source = MqttSensorSource("lab/device1", port=port, max_age_seconds=1.0)

    def start_broker():
        proc = subprocess.Popen(["mosquitto", "-p", str(port), "-v"])
        def broker_ready():
            if proc.poll() is not None:
                raise RuntimeError(f"broker exited with status {proc.returncode}")
            return listening(port)
        try:
            wait_for(broker_ready, 10)
            # Mosquitto 2.x defaults to local-only without a config file.
            # Independently check every listening endpoint before publishing.
            listeners = subprocess.check_output(["ss", "-H", "-ltn", "sport", "=", f":{port}"], text=True)
            endpoints = [line.split()[3] for line in listeners.splitlines() if line.strip()]
            if not endpoints or any(ep not in (f"127.0.0.1:{port}", f"[::1]:{port}") for ep in endpoints):
                raise RuntimeError(f"broker is not loopback-only: {endpoints}")
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            raise
        return proc

    def publish(payload, topic="lab/device1", retained=False):
        command = ["mosquitto_pub", "-h", "127.0.0.1", "-p", str(port),
                   "-t", topic, "-m", payload]
        if retained:
            command.append("-r")
        subprocess.run(command, check=True, timeout=5)

    def pending():
        with source._condition:
            return source._pending

    def ready():
        with source._condition:
            return source._ready

    def epoch():
        with source._condition:
            return source._epoch

    try:
        broker = start_broker()
        publish('{"a":99}', retained=True)
        source.start()
        assert source.read(0.5) is None, "retained message was consumed"
        publish('{"a":8}', topic="lab/device2")
        assert source.read(0.3) is None, "wrong topic was consumed"
        publish('{"a":1,"b":-2.5}')
        assert source.read(3) == {"a":1,"b":-2.5}
        token = source.continuity_token
        print("PASS startup, exact topic, retained rejection and numeric payload", flush=True)

        publish('{"a":2}')
        wait_for(lambda: pending() is not None)
        publish('{"a":3}')
        wait_for(lambda: pending() is not None and pending()[0] == {"a":3})
        assert source.read(0) == {"a":3}
        assert source.continuity_token != token
        print("PASS latest-value overwrite and continuity reset", flush=True)

        publish('{"a":4}')
        wait_for(lambda: pending() is not None)
        previous = epoch()
        publish('{"a":true}')
        wait_for(lambda: epoch() > previous)
        assert source.read(0) is None
        publish('{"a":5}')
        wait_for(lambda: pending() is not None)
        time.sleep(1.2)
        assert source.read(0) is None
        print("PASS malformed and stale payload rejection", flush=True)

        publish('{"a":6}')
        assert source.read(3) == {"a":6}
        token = source.continuity_token
        broker.terminate()
        broker.wait(timeout=5)
        broker = None
        wait_for(lambda: not ready())
        assert source.read(0.2) is None
        broker = start_broker()
        wait_for(ready, 20)
        publish('{"a":7}')
        assert source.read(3) == {"a":7}
        assert source.continuity_token != token
        print("PASS disconnect, reconnect and resubscribe", flush=True)

        source.stop()
        source.stop()
        assert source.read(0) is None
        print("PASS idempotent shutdown", flush=True)
    finally:
        source.stop()
        if broker is not None:
            broker.terminate()
            broker.wait(timeout=5)


if __name__ == "__main__":
    run()
