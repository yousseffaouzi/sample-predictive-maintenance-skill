"""Real loopback multi-device MQTT isolation test; consumer-paced, synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"edge_component"),str(ROOT)]
from main import _build_source
from examples.industrial_fleet.simulate import DEVICES, fleet_streams, publish_fleet
from examples.industrial_fleet.monitor import FleetMonitor, flags

PLAN={"motor-01":"stuck_at","pump-01":"lower_rail",
      "compressor-01":"loop_high_alarm","conveyor-01":"power_inconsistency"}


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


def run_case(seed,target,scenario,port):
    streams=fleet_streams(seed=seed,target=target,scenario=scenario)
    normal=fleet_streams(seed=seed)
    for name in streams:
        if name != target and streams[name] != normal[name]:
            raise AssertionError("unaffected device changed")
    monitor=FleetMonitor(DEVICES,seed)
    direct=FleetMonitor(DEVICES,seed)
    gates={d.device_id:threading.Event() for d in DEVICES}
    abort=threading.Event()
    sources={}
    tokens={}
    previous={}
    counts=dict.fromkeys(streams,0)
    first=None
    recovered=False
    report_count=0

    def paced(name):
        gate=gates[name]
        for row in streams[name]:
            if abort.is_set():
                return
            gate.clear()
            yield row
            if not gate.wait(15):
                raise TimeoutError(f"consumer stalled for {name}")

    try:
        with TemporaryDirectory() as directory:
            for d in DEVICES:
                path=Path(directory)/f"{d.device_id}.json"
                path.write_text(json.dumps({"topic":d.topic,"port":port,"max_age_seconds":10}))
                args=SimpleNamespace(local=True,source_config=path,interval=1,csv_path=None)
                source=_build_source("mqtt",args,ROOT)
                sources[d.device_id]=source
                source.start()
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(publish_fleet,DEVICES,
                                   {name:paced(name) for name in streams},
                                   port=port,interval=.001)
                try:
                    for i in range(40):
                        for d in DEVICES:
                            name=d.device_id
                            source=sources[name]
                            actual=source.read(5)
                            now=time.monotonic()
                            expected=streams[name][i]
                            if actual != expected:
                                raise AssertionError(f"sample mismatch {name}/{i}")
                            token=source.continuity_token
                            if i and (tokens[name]!=token or not 0<now-previous[name]<=10):
                                raise AssertionError(f"unexpected reset/gap {name}/{i}")
                            tokens[name],previous[name]=token,now
                            counts[name]+=1
                            report=monitor.observe(name,actual,now,token)
                            oracle=direct.observe(name,expected,now,token)
                            if report != oracle:
                                raise AssertionError(f"diagnostic parity {name}/{i}")
                            if report is not None:
                                json.dumps(report,allow_nan=False)
                                report_count+=1
                                assert report["device_id"]==name
                                active=flags(report)
                                if name != target:
                                    assert not any(active.values()), f"control alert on {name}"
                                else:
                                    if active[scenario] and first is None:
                                        first=i
                                    recovered=not active[scenario]
                            gates[name].set()
                    future.result(timeout=15)
                    for name,source in sources.items():
                        assert source.read(.05) is None, f"unexpected extra reading {name}"
                finally:
                    abort.set()
                    for gate in gates.values():
                        gate.set()
    finally:
        for source in sources.values():
            source.stop()
    assert first is not None and first>=10 and recovered
    assert all(v==40 for v in counts.values())
    assert report_count==144
    return {"seed":seed,"target":target,"scenario":scenario,"first_alert":first,
            "latency_samples":first-10,"recovered":recovered,
            "unaffected_peer_alerts":0,"received_by_device":counts,
            "diagnostic_parity_reports":report_count}


def run():
    cases=[]
    with broker() as port:
        for seed in (0,1,2):
            for target,scenario in PLAN.items():
                result=run_case(seed,target,scenario,port)
                print(f"PASS seed={seed} target={target} scenario={scenario}",file=sys.stderr,flush=True)
                cases.append(result)
    summary={"fault_cases":len(cases),"detected":sum(c["first_alert"] is not None for c in cases),
             "recovered":sum(c["recovered"] for c in cases),
             "unaffected_peer_windows":len(cases)*3,
             "unaffected_peer_alerts":sum(c["unaffected_peer_alerts"] for c in cases),
             "received":sum(sum(c["received_by_device"].values()) for c in cases),
             "diagnostic_parity_reports":sum(c["diagnostic_parity_reports"] for c in cases)}
    print(json.dumps({"schema_version":1,"origin":"synthetic","transport":"real_loopback_mqtt",
                      "pacing":"consumer_acknowledged","summary":summary,"cases":cases},
                     indent=2,allow_nan=False),flush=True)
    assert summary=={"fault_cases":12,"detected":12,"recovered":12,"unaffected_peer_windows":36,
                     "unaffected_peer_alerts":0,"received":1920,"diagnostic_parity_reports":1728}


if __name__=="__main__":
    run()
