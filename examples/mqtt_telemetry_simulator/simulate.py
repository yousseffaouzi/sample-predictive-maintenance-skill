"""Deterministic synthetic DC motor telemetry, optionally published to local MQTT.

This is an illustrative signal generator, not a calibrated motor model.
No fault labels, timing metadata or device identifiers enter feature payloads.
"""
import argparse
import json
import math
import random
import sys
import threading
import time

SCENARIOS = (
    "normal", "missing_channel", "stuck_at", "lower_rail", "upper_rail",
    "loop_low_alarm", "loop_high_alarm", "intermittent_dropout",
    "sustained_dropout", "power_inconsistency",
)
MAX_SAMPLES = 10000
FEATURES = (
    "supply_voltage_v", "motor_current_a", "electrical_power_w",
    "motor_temperature_c", "rot_speed_rpm", "adc_code", "transmitter_current_ma",
)


def generate_readings(seed=42, samples=40, scenario="normal", onset=10, length=8):
    """Return matched synthetic readings; onset is a zero-based sample index."""
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    if type(samples) is not int or not 1 <= samples <= MAX_SAMPLES:
        raise ValueError("invalid sample count")
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    if type(onset) is not int or type(length) is not int:
        raise ValueError("onset and length must be integers")
    if scenario not in ("normal", "missing_channel"):
        if onset < 5 or length < 6 or onset + length >= samples:
            raise ValueError("fault requires five baseline, six fault and one recovery sample")
    rng = random.Random(seed)
    rows = []
    for i in range(samples):
        voltage = round(24 + 0.25 * math.sin(i * 0.29) + rng.uniform(-0.05, 0.05), 4)
        current = round(2.5 + 0.35 * math.sin(i * 0.51) + rng.uniform(-0.03, 0.03), 4)
        rows.append({
            "supply_voltage_v": voltage,
            "motor_current_a": current,
            "electrical_power_w": round(voltage * current, 5),
            "motor_temperature_c": round(45 + 1.5 * math.sin(i * 0.13) + rng.uniform(-0.1, 0.1), 4),
            "rot_speed_rpm": round(1450 + 25 * math.sin(i * 0.37) + rng.uniform(-2, 2), 4),
            "adc_code": int(2048 + 350 * math.sin(i * 0.47) + rng.uniform(-8, 8)),
            "transmitter_current_ma": round(12 + 2 * math.sin(i * 0.31) + rng.uniform(-0.04, 0.04), 4),
        })
    if scenario == "missing_channel":
        for row in rows:
            del row["motor_temperature_c"]
    elif scenario != "normal":
        for i in range(onset, onset + length):
            row = rows[i]
            if scenario == "stuck_at":
                row["adc_code"] = rows[onset - 1]["adc_code"]
            elif scenario in ("lower_rail", "upper_rail"):
                row["adc_code"] = 0 if scenario == "lower_rail" else 4095
            elif scenario in ("loop_low_alarm", "loop_high_alarm"):
                row["transmitter_current_ma"] = 3.5 if scenario == "loop_low_alarm" else 22.0
            elif scenario == "sustained_dropout" or (
                scenario == "intermittent_dropout" and (i - onset) % 2 == 0
            ):
                del row["motor_current_a"]
            elif scenario == "power_inconsistency":
                row["electrical_power_w"] = round(row["electrical_power_w"] + 20, 5)
    return rows


def encode_reading(reading):
    return json.dumps(reading, allow_nan=False, separators=(",", ":"), sort_keys=True)


def publish_readings(rows, topic, host="127.0.0.1", port=1883, interval=1.0):
    """Publish to a loopback broker only, with one connection per run."""
    if host not in ("127.0.0.1", "::1"):
        raise ValueError("only loopback MQTT brokers are supported")
    if (not isinstance(topic, str) or not topic or
            any(c in topic for c in ("+", "#", "\x00")) or
            len(topic.encode("utf-8")) > 65535 or topic.startswith("$share/")):
        raise ValueError("an exact MQTT topic is required")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid port")
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be finite and positive")
    import paho.mqtt.client as mqtt

    ready = threading.Event()
    disconnected = threading.Event()
    failures = []

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            failures.append(str(reason_code))
        ready.set()

    def on_disconnect(client, userdata, flags, reason_code, properties):
        disconnected.set()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311,
                         clean_session=True, reconnect_on_failure=False)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    try:
        client.connect_async(host, port, keepalive=30)
        if client.loop_start() != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError("publisher network loop failed")
        if not ready.wait(10) or failures or disconnected.is_set():
            raise RuntimeError("publisher connection failed")
        for i, row in enumerate(rows):
            if i and disconnected.wait(interval):
                raise RuntimeError("publisher disconnected")
            if disconnected.is_set():
                raise RuntimeError("publisher disconnected")
            info = client.publish(topic, encode_reading(row), qos=0, retain=False)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError("publish request failed")
            info.wait_for_publish(timeout=5)
            if not info.is_published():
                raise RuntimeError("publish timed out")
    finally:
        try:
            client.disconnect()
        finally:
            client.loop_stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    parser.add_argument("--onset", type=int, default=10)
    parser.add_argument("--length", type=int, default=8)
    parser.add_argument("--mqtt-topic", help="Publish instead of writing JSONL to stdout")
    parser.add_argument("--mqtt-host", choices=["127.0.0.1", "::1"], default="127.0.0.1")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()
    try:
        rows = generate_readings(args.seed, args.samples, args.scenario, args.onset, args.length)
        print(json.dumps({"origin": "synthetic", "scenario": args.scenario,
                          "seed": args.seed, "samples": args.samples,
                          "onset": args.onset, "length": args.length}), file=sys.stderr)
        if args.mqtt_topic is not None:
            publish_readings(rows, args.mqtt_topic, args.mqtt_host, args.mqtt_port, args.interval)
        else:
            for row in rows:
                print(encode_reading(row))
    except (ValueError, OSError, RuntimeError, ImportError) as exc:
        parser.exit(1, f"Simulation failed: {exc}\n")


if __name__ == "__main__":
    main()
