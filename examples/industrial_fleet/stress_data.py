"""Deterministic synthetic equipment stress, distinct from sensor corruption."""
import hashlib
import random

import pandas as pd

from examples.industrial_fleet.simulate import Device, DEVICES, PROFILES, readings

FEATURES = ("supply_voltage_v", "motor_current_a", "electrical_power_w",
            "motor_temperature_c", "rot_speed_rpm")
LABEL = "label_synthetic_stress"
TRAIN_DEVICES = tuple(Device(f"{kind}-train-{i}", kind)
                      for kind in PROFILES for i in range(1, 4))
TEST_DEVICES = tuple(Device(f"{kind}-test-01", kind) for kind in PROFILES)
LIVE_DEVICES = DEVICES
TRAIN_SEEDS = (101, 102, 103)
TEST_SEEDS = (201, 202)
LIVE_SEED = 301


def stress_stream(device, seed, samples=80, onset=20, length=30):
    """Return (raw features, separate binary labels) with a coherent stress interval.

    Illustrative overload/thermal stress, NOT a physical failure forecast.
    Electrical power follows V*I; ADC and loop signals are not corrupted.
    """
    if any(type(x) is not int for x in (samples,onset,length)) or not (
        1 <= onset < samples and 1 <= length < samples-onset
    ):
        raise ValueError("stress requires normal prefix and recovery suffix")
    rows = readings(device, seed, samples)
    rng = random.Random(int.from_bytes(hashlib.sha256(
        f"stress:{device.device_id}:{seed}".encode()).digest()[:8], "big"))
    # Per-device/run variation is independent of the stress label.
    current_offset = rng.uniform(-.08,.08)
    temperature_offset = rng.uniform(-.8,.8)
    speed_offset = rng.uniform(-10,10)
    overload = rng.uniform(.35,.65)
    heating = rng.uniform(9,15)
    speed_loss = rng.uniform(.05,.10)
    labels = []
    for i,row in enumerate(rows):
        active = onset <= i < onset+length
        current = row["motor_current_a"] + current_offset
        temp = row["motor_temperature_c"] + temperature_offset
        speed = row["rot_speed_rpm"] + speed_offset
        if active:
            current *= 1+overload
            temp += heating
            speed *= 1-speed_loss
        row["motor_current_a"] = round(current,4)
        row["motor_temperature_c"] = round(temp,4)
        row["rot_speed_rpm"] = round(speed,4)
        row["electrical_power_w"] = round(row["supply_voltage_v"]*row["motor_current_a"],5)
        labels.append(int(active))
    return rows, labels


def dataset(devices, seeds):
    """Keep identity and labels separate from the five common model features."""
    records, manifest = [], []
    for device in devices:
        for seed in seeds:
            # Different intervals, predetermined without looking at model outputs.
            onset = 17 + seed % 8
            length = 27 + seed % 9
            rows, labels = stress_stream(device,seed,onset=onset,length=length)
            for i,(row,label) in enumerate(zip(rows,labels)):
                records.append({**{key:row[key] for key in FEATURES},LABEL:label})
                manifest.append({"device_id":device.device_id,"equipment":device.equipment,
                                 "seed":seed,"sample_index":i})
    return pd.DataFrame(records,columns=[*FEATURES,LABEL]), pd.DataFrame(manifest)


def splits():
    train, train_meta = dataset(TRAIN_DEVICES, TRAIN_SEEDS)
    test, test_meta = dataset(TEST_DEVICES, TEST_SEEDS)
    if set(train_meta.device_id) & set(test_meta.device_id):
        raise AssertionError("device leakage")
    if set(train_meta.seed) & set(test_meta.seed):
        raise AssertionError("seed leakage")
    if set(train_meta.device_id) & {d.device_id for d in LIVE_DEVICES}:
        raise AssertionError("live device leakage")
    # Reject exact feature duplicates across train and test, not merely duplicate IDs.
    a = set(map(tuple,train[list(FEATURES)].itertuples(index=False,name=None)))
    b = set(map(tuple,test[list(FEATURES)].itertuples(index=False,name=None)))
    if a & b:
        raise AssertionError("duplicate feature row across splits")
    return train,test,train_meta,test_meta
