"""Illustrative multi-equipment telemetry; no calibrated plant or hardware model."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import math
import random
import re
import sys

from examples.mqtt_telemetry_simulator.simulate import (
    SCENARIOS, generate_readings, publish_readings,
)


@dataclass(frozen=True)
class Device:
    device_id: str
    equipment: str

    def __post_init__(self):
        if not isinstance(self.device_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.device_id):
            raise ValueError("invalid device identity")
        if self.equipment not in PROFILES:
            raise ValueError("unknown equipment profile")

    @property
    def topic(self):
        return f"pdm/fleet/{self.device_id}"


# Nominal illustrative values: current A, temperature C, rotational speed RPM.
PROFILES = {"motor": (2.5, 45, 1450), "pump": (3.2, 48, 1800),
            "compressor": (4.0, 58, 2200), "conveyor": (1.8, 38, 900)}
DEVICES = tuple(Device(f"{name}-01", name) for name in PROFILES)


def device_seed(device, seed):
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("seed must be a uint32 integer")
    key = f"{seed}:{device.device_id}:{device.equipment}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def readings(device, seed=42, samples=40, scenario="normal", onset=10, length=8):
    """Create a paired deterministic stream for one independently seeded asset."""
    if not isinstance(device, Device):
        raise ValueError("expected Device")
    stable = device_seed(device, seed)
    # Use the accepted generator for input validation and base electronics.
    rows = generate_readings(stable, samples, scenario, onset, length)
    current, temperature, speed = PROFILES[device.equipment]
    rng = random.Random(stable ^ 0xA86C)
    for i, row in enumerate(rows):
        phase = i * .29
        if "motor_current_a" in row:
            row["motor_current_a"] = round(row["motor_current_a"] + current - 2.5, 4)
            row["electrical_power_w"] = round(row["supply_voltage_v"] * row["motor_current_a"], 5)
            if scenario == "power_inconsistency" and onset <= i < onset + length:
                row["electrical_power_w"] = round(row["electrical_power_w"] + 20, 5)
        else:
            # The current measurement is missing, not the physical current.
            # Reconstruct the matching normal power separately below.
            pass
        if "motor_temperature_c" in row:
            row["motor_temperature_c"] = round(row["motor_temperature_c"] + temperature - 45, 4)
        row["rot_speed_rpm"] = round(row["rot_speed_rpm"] + speed - 1450, 4)
        jitter = rng.uniform(-.01, .01)
        if device.equipment == "motor":
            row["vibration_mm_s"] = round(1.5 + .3 * math.sin(phase) + jitter, 4)
        elif device.equipment == "pump":
            row["pressure_bar"] = round(3 + .2 * math.sin(phase) + jitter, 4)
            row["flow_l_min"] = round(35 + 3 * math.sin(phase) + jitter, 4)
            row["vibration_mm_s"] = round(2 + .3 * math.sin(phase) + jitter, 4)
        elif device.equipment == "compressor":
            row["pressure_bar"] = round(6 + .3 * math.sin(phase) + jitter, 4)
            row["discharge_temperature_c"] = round(70 + 2 * math.sin(phase) + jitter, 4)
            row["vibration_mm_s"] = round(2.5 + .4 * math.sin(phase) + jitter, 4)
        else:
            row["belt_speed_m_s"] = round(1.2 + .1 * math.sin(phase) + jitter, 4)
            row["torque_nm"] = round(4 + .4 * math.sin(phase) + jitter, 4)
            row["load_percent"] = round(45 + 5 * math.sin(phase) + jitter, 4)
    if scenario in ("intermittent_dropout", "sustained_dropout"):
        normal = readings(device, seed, samples)
        for i, row in enumerate(rows):
            if "motor_current_a" not in row:
                row["electrical_power_w"] = normal[i]["electrical_power_w"]
    return rows


def fleet_streams(devices=DEVICES, *, seed=42, samples=40, target=None,
                  scenario="normal", onset=10, length=8):
    devices = tuple(devices)
    if not 1 <= len(devices) <= 16 or any(not isinstance(d, Device) for d in devices):
        raise ValueError("provide 1 to 16 devices")
    ids = [d.device_id for d in devices]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate device identity")
    if scenario not in SCENARIOS:
        raise ValueError("unknown fault scenario")
    if scenario == "normal":
        if target is not None:
            raise ValueError("normal run cannot have a fault target")
    elif target not in ids:
        raise ValueError("fault target must identify one configured device")
    return {d.device_id: readings(d, seed, samples, scenario if d.device_id == target else "normal",
                                 onset, length) for d in devices}


def envelopes(devices, streams):
    """Offline routing metadata stays outside numeric feature dictionaries."""
    for i in range(len(next(iter(streams.values())))):
        for device in devices:
            yield {"device_id":device.device_id,"equipment":device.equipment,
                   "sample_index":i,"features":streams[device.device_id][i]}


def publish_fleet(devices, streams, *, port=1883, interval=1.0):
    """One independent exact topic/publisher per device on a local broker."""
    devices = tuple(devices)
    if not 1 <= len(devices) <= 16 or len({d.device_id for d in devices}) != len(devices):
        raise ValueError("invalid device fleet")
    if set(streams) != {d.device_id for d in devices}:
        raise ValueError("stream/device mapping mismatch")
    with ThreadPoolExecutor(max_workers=len(devices)) as pool:
        futures = [pool.submit(publish_readings, streams[d.device_id], d.topic,
                               port=port, interval=interval) for d in devices]
        for future in futures:
            future.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--samples",type=int,default=40)
    parser.add_argument("--target",choices=[d.device_id for d in DEVICES])
    parser.add_argument("--scenario",choices=SCENARIOS,default="normal")
    parser.add_argument("--onset",type=int,default=10)
    parser.add_argument("--length",type=int,default=8)
    parser.add_argument("--mqtt",action="store_true")
    parser.add_argument("--port",type=int,default=1883)
    parser.add_argument("--interval",type=float,default=1)
    args = parser.parse_args()
    try:
        streams = fleet_streams(seed=args.seed,samples=args.samples,target=args.target,
                                scenario=args.scenario,onset=args.onset,length=args.length)
        print(json.dumps({"origin":"synthetic","seed":args.seed,"target":args.target,
                          "scenario":args.scenario,"onset":args.onset,"length":args.length,
                          "samples_per_device":args.samples,
                          "devices":[{"device_id":d.device_id,"equipment":d.equipment,"topic":d.topic}
                                     for d in DEVICES]}),file=sys.stderr)
        if args.mqtt:
            publish_fleet(DEVICES,streams,port=args.port,interval=args.interval)
        else:
            for row in envelopes(DEVICES,streams):
                print(json.dumps(row,allow_nan=False,sort_keys=True))
    except (ValueError,RuntimeError,OSError,ImportError) as exc:
        parser.exit(1,f"Fleet simulation failed: {exc}\n")


if __name__ == "__main__":
    main()
