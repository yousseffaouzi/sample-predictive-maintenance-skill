"""PDM-04C paired synthetic experiments over real loopback MQTT.

The publisher is paced by the test consumer, not a throughput benchmark.
Ground truth is held outside feature payloads. No trained model or AWS calls.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "edge_component"), str(ROOT)]

import pandas as pd
from examples.mqtt_telemetry_simulator.simulate import (
    SCENARIOS, generate_readings, publish_readings,
)
from sensor_sources.mqtt_source import MqttSensorSource
from main import EdgeInferenceComponent
from pdm.monitoring import CurrentLoopConfig, capture_baseline, EdgeSensorMonitor

SEEDS = (0, 1, 2)
SAMPLES = 40
ONSET = 10
LENGTH = 8
WINDOW = 16
PERSISTENCE = 4
TOPIC = "pdm/lab/motor1"


def config(seed):
    ref = pd.DataFrame(generate_readings(seed=seed + 1000003, samples=120))
    return {
        "window_samples": WINDOW, "warmup_samples": 5, "report_every": 1,
        "max_gap_seconds": 10, "min_samples": 5,
        "baselines": [asdict(x) for x in capture_baseline(ref, ["motor_temperature_c"])],
        "flatlines": {"adc_code": {"tolerance": 0, "min_consecutive_samples": PERSISTENCE}},
        "saturation": {"adc_code": {"lower_limit": 0, "upper_limit": 4095,
                                   "min_consecutive_samples": PERSISTENCE}},
        "current_loops": {"transmitter_current_ma": asdict(CurrentLoopConfig.ne43_example(PERSISTENCE))},
        "dropouts": {"motor_current_a": {"min_recovered_episodes": 3, "sustained_run_samples": PERSISTENCE}},
        "plausibility": {"power": {"relation": "dc_power", "measured": "electrical_power_w",
                                  "inputs": ["supply_voltage_v", "motor_current_a"],
                                  "absolute_tolerance": 1, "relative_tolerance": 0.05,
                                  "min_consecutive_samples": PERSISTENCE}},
    }


def flags(report):
    d = report["diagnostics"]
    return {
        "missing_channel": d["availability"][0]["status"] == "missing_column",
        "stuck_at": d["flatlines"][0]["status"] == "suspected_flatline",
        "lower_rail": d["saturation"][0]["lower"]["longest_run"] >= PERSISTENCE,
        "upper_rail": d["saturation"][0]["upper"]["longest_run"] >= PERSISTENCE,
        "loop_low_alarm": d["current_loops"][0]["low_alarm_suspected"],
        "loop_high_alarm": d["current_loops"][0]["high_alarm_suspected"],
        "intermittent_dropout": d["dropouts"][0]["intermittent_suspected"],
        "sustained_dropout": d["dropouts"][0]["sustained_suspected"],
        "power_inconsistency": d["plausibility"][0]["status"] == "suspected_inconsistency",
    }


@contextmanager
def broker():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(["mosquitto", "-p", str(port)])
    try:
        deadline = time.monotonic() + 10
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"broker exited: {proc.returncode}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("broker startup timeout")
                time.sleep(0.05)
        listeners = subprocess.check_output(["ss", "-H", "-ltn", "sport", "=", f":{port}"], text=True)
        endpoints = [line.split()[3] for line in listeners.splitlines() if line.strip()]
        if not endpoints or any(ep not in (f"127.0.0.1:{port}", f"[::1]:{port}") for ep in endpoints):
            raise RuntimeError(f"broker is not loopback-only: {endpoints}")
        yield port
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


class DeterministicStubModel:
    """Only checks the actual component's feature alignment and output contract."""
    def predict(self, frame):
        score = float(frame.fillna(0).sum(axis=1).iloc[0])
        return SimpleNamespace(predictions=pd.DataFrame([{"score": score}]))


def prediction(component, reading):
    result = component.predict(reading)
    result.pop("timestamp")
    return result


def evaluate(rows, seed, port):
    monitor = EdgeSensorMonitor(config(seed))
    direct = EdgeSensorMonitor(config(seed))
    source = MqttSensorSource(TOPIC, port=port, max_age_seconds=5)
    component = EdgeInferenceComponent(ROOT, source, interval=1, local_mode=True)
    component.model = DeterministicStubModel()
    component.formulation = "qualification_stub"
    component.feature_names = list(generate_readings(seed=seed, samples=1)[0])
    gate = threading.Event()
    abort = threading.Event()
    observations = []
    names = SCENARIOS[1:]
    first = dict.fromkeys(names)
    last = dict.fromkeys(names, False)
    token = None
    previous = None
    report_count = 0

    def paced_rows():
        for row in rows:
            if abort.is_set():
                return
            gate.clear()
            yield row
            if not gate.wait(10):
                raise TimeoutError("consumer did not acknowledge sample")

    source.start()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            publisher = pool.submit(publish_readings, paced_rows(), TOPIC,
                                    port=port, interval=0.001)
            try:
                for position, expected in enumerate(rows):
                    observed = source.read(5)
                    received_at = time.monotonic()
                    if observed != expected:
                        raise AssertionError(f"sample {position}: missing, reordered or changed payload")
                    current_token = source.continuity_token
                    if position and current_token != token:
                        raise AssertionError("unexpected acquisition continuity reset")
                    if previous is not None and not 0 < received_at - previous <= monitor.max_gap_seconds:
                        raise AssertionError("unexpected receipt gap")
                    token, previous = current_token, received_at
                    observations.append(observed)
                    report = monitor.observe(observed, received_at)
                    oracle = direct.observe(expected, received_at)
                    if report != oracle:
                        raise AssertionError("direct and transported diagnostic reports differ")
                    if prediction(component, observed) != prediction(component, expected):
                        raise AssertionError("transport changed stub prediction output")
                    if report is not None:
                        json.dumps(report, allow_nan=False)
                        report_count += 1
                        last = flags(report)
                        for name, active in last.items():
                            if active and first[name] is None:
                                first[name] = position
                    gate.set()
                publisher.result(timeout=15)
                if source.read(0.1) is not None:
                    raise AssertionError("unexpected extra message")
            finally:
                abort.set()
                gate.set()
    finally:
        source.stop()
    if report_count != len(rows) - 4:
        raise AssertionError("unexpected monitor warm-up or report cadence")
    return {"received": len(observations), "sent": len(rows),
            "first_alert_positions": first, "last_alert_flags": last,
            "reports": report_count, "prediction_parity_samples": len(observations)}


def run():
    cases = []
    with broker() as port:
        for seed in SEEDS:
            for name in SCENARIOS[1:]:
                control = evaluate(generate_readings(seed, SAMPLES), seed, port)
                fault = evaluate(generate_readings(seed, SAMPLES, name, ONSET, LENGTH), seed, port)
                first = fault["first_alert_positions"][name]
                schema_fault = name == "missing_channel"
                premature = not schema_fault and first is not None and first < ONSET
                detected = first is not None and not premature
                recovered = None if schema_fault else not fault["last_alert_flags"][name]
                cases.append({"seed": seed, "scenario": name,
                              "onset": None if schema_fault else ONSET,
                              "detected": detected, "premature": premature,
                              "control_target_alert": control["first_alert_positions"][name] is not None,
                              "control_any_alert": any(v is not None for v in control["first_alert_positions"].values()),
                              "latency_samples": first - ONSET if detected and not schema_fault else None,
                              "recovered_by_end": recovered, "control": control, "fault": fault})
                print(f"seed={seed} scenario={name} detected={detected} first={first} recovered={recovered}",
                      file=sys.stderr, flush=True)
    latencies = [c["latency_samples"] for c in cases if c["latency_samples"] is not None]
    runs = [c[k] for c in cases for k in ("control", "fault")]
    summary = {
        "fault_cases": len(cases), "detected": sum(c["detected"] for c in cases),
        "control_windows": len(cases),
        "control_target_alerts": sum(c["control_target_alert"] for c in cases),
        "control_any_alerts": sum(c["control_any_alert"] for c in cases),
        "premature_alerts": sum(c["premature"] for c in cases),
        "temporal_cases": sum(c["onset"] is not None for c in cases),
        "recovered_temporal_cases": sum(c["recovered_by_end"] is True for c in cases),
        "median_latency_samples": statistics.median(latencies) if latencies else None,
        "max_latency_samples": max(latencies) if latencies else None,
        "sent": sum(r["sent"] for r in runs), "received": sum(r["received"] for r in runs),
        "stub_prediction_parity_samples": sum(r["prediction_parity_samples"] for r in runs),
    }
    return {"schema_version": 1, "origin": "synthetic", "transport": "real_loopback_mqtt",
            "pacing": "consumer_acknowledged_test_only", "seeds": list(SEEDS),
            "window_samples": WINDOW, "cases": cases, "summary": summary}


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, indent=2, allow_nan=False), flush=True)
    s = result["summary"]
    if not (s["fault_cases"] == s["detected"] == 27
            and s["control_target_alerts"] == s["control_any_alerts"] == s["premature_alerts"] == 0
            and s["recovered_temporal_cases"] == s["temporal_cases"] == 24
            and s["sent"] == s["received"] == s["stub_prediction_parity_samples"] == 2160):
        raise SystemExit("PDM-04C acceptance gate failed")
