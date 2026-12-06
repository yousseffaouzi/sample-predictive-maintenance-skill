"""Disposable local-only Mosquitto broker, reused from qualified PDM06B."""
from contextlib import contextmanager
import socket
import subprocess
import time

@contextmanager
def broker():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    proc=subprocess.Popen(["mosquitto","-p",str(port)])
    try:
        deadline=time.monotonic()+10
        while True:
            if proc.poll() is not None:
                raise RuntimeError("broker startup failed")
            try:
                with socket.create_connection(("127.0.0.1",port),timeout=.2):
                    break
            except OSError:
                if time.monotonic()>=deadline:
                    raise
                time.sleep(.05)
        output=subprocess.check_output(["ss","-H","-ltn","sport","=",f":{port}"],text=True)
        endpoints=[line.split()[3] for line in output.splitlines() if line.strip()]
        if not endpoints or any(ep not in (f"127.0.0.1:{port}",f"[::1]:{port}") for ep in endpoints):
            raise RuntimeError(f"broker not loopback-only: {endpoints}")
        yield port
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

