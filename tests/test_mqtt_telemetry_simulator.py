"""Offline contract tests for the independent synthetic telemetry example."""
import json
import math
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from examples.mqtt_telemetry_simulator.simulate import (
        FEATURES, SCENARIOS, encode_reading, generate_readings, publish_readings,
    )


def test_reproducible_normal_and_physics():
    rows = generate_readings()
    assert rows == generate_readings()
    assert rows != generate_readings(seed=43)
    assert len(rows) == 40
    for row in rows:
        assert set(row) == set(FEATURES)
        assert all(type(v) in (int, float) and math.isfinite(v) for v in row.values())
        assert 0 < row["adc_code"] < 4095
        assert 4 < row["transmitter_current_ma"] < 20
        assert row["electrical_power_w"] == pytest.approx(
            row["supply_voltage_v"] * row["motor_current_a"], abs=0.000006)
        assert json.loads(encode_reading(row)) == row


@pytest.mark.parametrize("scenario,feature", [
    ("stuck_at", "adc_code"), ("lower_rail", "adc_code"),
    ("upper_rail", "adc_code"), ("loop_low_alarm", "transmitter_current_ma"),
    ("loop_high_alarm", "transmitter_current_ma"),
    ("intermittent_dropout", "motor_current_a"), ("sustained_dropout", "motor_current_a"),
    ("power_inconsistency", "electrical_power_w"),
])
def test_paired_fault_changes_only_target(scenario, feature):
    baseline = generate_readings(seed=7)
    fault = generate_readings(seed=7, scenario=scenario)
    assert fault == generate_readings(seed=7, scenario=scenario)
    assert fault[:10] == baseline[:10]
    assert fault[18:] == baseline[18:]
    assert fault != baseline
    for a, b in zip(baseline, fault):
        assert {k:v for k,v in a.items() if k != feature} == {k:v for k,v in b.items() if k != feature}


def test_fault_values_and_dropout():
    expected = {"lower_rail":("adc_code",0), "upper_rail":("adc_code",4095),
                "loop_low_alarm":("transmitter_current_ma",3.5),
                "loop_high_alarm":("transmitter_current_ma",22.0)}
    for scenario, (key, value) in expected.items():
        assert all(r[key] == value for r in generate_readings(scenario=scenario)[10:18])
    rows = generate_readings(scenario="stuck_at")
    assert all(r["adc_code"] == rows[9]["adc_code"] for r in rows[10:18])
    for scenario, missing in [("intermittent_dropout", [10,12,14,16]),
                              ("sustained_dropout", list(range(10,18)))]:
        assert [i for i,r in enumerate(generate_readings(scenario=scenario))
                if "motor_current_a" not in r] == missing
    rows = generate_readings(scenario="power_inconsistency")
    assert all(abs(r["electrical_power_w"] - r["supply_voltage_v"] * r["motor_current_a"] - 20) < 1e-5
               for r in rows[10:18])


def test_missing_channel_entire_window():
    baseline = generate_readings()
    fault = generate_readings(scenario="missing_channel")
    assert fault == [{k:v for k,v in row.items() if k != "motor_temperature_c"} for row in baseline]


@pytest.mark.parametrize("kwargs", [
    {"seed":True}, {"samples":0}, {"samples":10001}, {"samples":True},
    {"scenario":"unknown"}, {"scenario":"stuck_at","onset":4},
    {"scenario":"stuck_at","length":5}, {"scenario":"stuck_at","samples":18},
    {"scenario":"stuck_at","onset":True},
])
def test_invalid_generation(kwargs):
    with pytest.raises(ValueError):
        generate_readings(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"host":"remote"}, {"topic":"lab/#"}, {"port":0}, {"interval":0},
    {"interval":float("nan")}, {"topic":""},
])
def test_invalid_publish_config(kwargs):
    with pytest.raises(ValueError):
        publish_readings([], **({"topic":"lab/device1"} | kwargs))
