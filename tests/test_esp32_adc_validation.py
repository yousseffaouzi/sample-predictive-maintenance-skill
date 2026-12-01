"""Offline validation of the ESP32 capture/replay evidence contract."""

from dataclasses import asdict
import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

# Examples are intentionally outside the installed pdm package. Make the
# repository root importable only while loading the local example modules.
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from examples.esp32_adc_validation.analyze import (
        Sample, analyze_capture, load_capture, parse_sample,
    )
    from examples.esp32_adc_validation.capture import capture_stream


def line(seq, uptime, code):
    return json.dumps({"schema_version": 1, "seq": seq, "uptime_ms": uptime,
                       "adc_code": code}) + "\n"


def fixture_lines(n=40):
    return [line(i+50, i*100+1000, 1000+i*10) for i in range(n)]


def test_parse_and_capture_preserve_actual_codes():
    samples = load_capture(fixture_lines())
    assert samples[0] == Sample(50, 1000, 1000)
    assert samples[-1] == Sample(89, 4900, 1390)
    report = analyze_capture(samples)
    assert report["capture_origin"] == "unverified"
    assert report["software_injection"] is None
    assert report["sample_count"] == 40
    assert all(v is None for v in report["control"]["first_alert_positions"].values())
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("mode,latency", [
    ("stuck_at", 2), ("lower_rail", 3), ("upper_rail", 3),
    ("intermittent_dropout", 5), ("sustained_dropout", 3),
])
def test_paired_injections_are_reproducible_and_nonmutating(mode, latency):
    samples = load_capture(fixture_lines())
    original = [asdict(s) for s in samples]
    report = analyze_capture(samples, mode)
    event = report["software_injection"]
    assert event["detected_without_control_alert"]
    assert not event["target_control_alert"]
    assert not event["target_premature_alert"]
    assert event["latency_samples"] == latency
    assert event["changed_samples"] > 0
    assert report == analyze_capture(samples, mode)
    assert [asdict(s) for s in samples] == original
    json.dumps(report, allow_nan=False)


def test_control_alert_prevents_attribution():
    samples = [Sample(i, i*100, 1000) for i in range(40)]
    event = analyze_capture(samples, "stuck_at")["software_injection"]
    assert event["target_control_alert"]
    assert event["target_premature_alert"]
    assert not event["detected_without_control_alert"]
    assert event["latency_samples"] is None
    assert event["changed_samples"] == 0


@pytest.mark.parametrize("bad", [
    "boot log", "null", '{"schema_version":1,"seq":0,"uptime_ms":0,"adc_code":true}',
    '{"schema_version":1,"seq":0,"uptime_ms":0,"adc_code":4096}',
    '{"schema_version":1,"seq":0,"uptime_ms":0,"adc_code":null}',
    '{"schema_version":1,"seq":0,"seq":0,"uptime_ms":0,"adc_code":1}',
    '{"schema_version":2,"seq":0,"uptime_ms":0,"adc_code":1}',
    '{"schema_version":1,"seq":-1,"uptime_ms":0,"adc_code":1}',
])
def test_invalid_wire_records(bad):
    with pytest.raises(ValueError):
        parse_sample(bad)


@pytest.mark.parametrize("second,match", [
    (line(52, 1100, 1), "nonconsecutive"),
    (line(50, 1100, 1), "nonconsecutive"),
    (line(51, 900, 1), "uptime"),
    (line(51, 1600, 1), "gap"),
])
def test_lost_duplicate_restarted_and_gapped_samples(second, match):
    with pytest.raises(ValueError, match=match):
        load_capture([line(50, 1000, 1), second])


@pytest.mark.parametrize("kwargs", [
    {"onset": 2}, {"length": 5}, {"onset": 32, "length": 8},
    {"mode": "unsupported"},
])
def test_invalid_injection_bounds(kwargs):
    args = {"mode": "stuck_at", **kwargs}
    with pytest.raises(ValueError):
        analyze_capture(load_capture(fixture_lines()), **args)


def test_capture_stream_skips_boot_noise_then_preserves_records():
    port = Mock()
    port.readline.side_effect = [b"boot message\n", *[s.encode() for s in fixture_lines(5)]]
    output = io.StringIO()
    assert capture_stream(port, output, 5) == 5
    assert load_capture(output.getvalue().splitlines()) == load_capture(fixture_lines(5))


@pytest.mark.parametrize("bad", [b"", b"corrupt\n", b'{"partial":', line(52, 1100, 1).encode()])
def test_capture_stream_fails_after_first_record(bad):
    port = Mock()
    port.readline.side_effect = [line(50, 1000, 1).encode(), bad]
    output = io.StringIO()
    with pytest.raises((ValueError, TimeoutError)):
        capture_stream(port, output, 5)
    assert len(output.getvalue().splitlines()) == 1
