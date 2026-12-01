"""Analyze a contiguous ESP32 ADC JSONL recording, with optional software faults.

Run from the repository root:
    python -m examples.esp32_adc_validation.analyze capture.jsonl
No cloud calls or automatic hardware qualification claims.
"""

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Iterable

from pdm.monitoring import EdgeSensorMonitor


MAX_SAMPLES = 6000
MAX_UINT32 = 2**32 - 1
MODES = ("stuck_at", "lower_rail", "upper_rail", "intermittent_dropout", "sustained_dropout")
WARMUP = 5
PERSISTENCE = 4


@dataclass(frozen=True)
class Sample:
    seq: int
    uptime_ms: int
    adc_code: int


def parse_sample(line: str) -> Sample:
    """Strict firmware record; reject duplicate keys and invalid amplitudes."""
    def object_pairs(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("duplicate JSON key")
            out[key] = value
        return out

    try:
        record = json.loads(line, object_pairs_hook=object_pairs)
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid sample JSON") from exc
    fields = {"schema_version", "seq", "uptime_ms", "adc_code"}
    if not isinstance(record, dict) or set(record) != fields:
        raise ValueError("unexpected sample schema")
    if any(type(record[key]) is not int for key in fields):
        raise ValueError("sample fields must be integers")
    if record["schema_version"] != 1:
        raise ValueError("unsupported sample schema version")
    if not (0 <= record["seq"] <= MAX_UINT32 and
            0 <= record["uptime_ms"] <= MAX_UINT32 and
            0 <= record["adc_code"] <= 4095):
        raise ValueError("sample fields out of range")
    return Sample(record["seq"], record["uptime_ms"], record["adc_code"])


def validate_next(previous: Sample, current: Sample, max_gap_ms: int = 500) -> None:
    if current.seq != previous.seq + 1:
        raise ValueError("nonconsecutive sequence: lost, duplicate or restarted samples")
    delta = current.uptime_ms - previous.uptime_ms
    if not 0 < delta <= max_gap_ms:
        raise ValueError("non-increasing uptime or excessive acquisition gap")


def load_capture(lines: Iterable[str], max_gap_ms: int = 500) -> list[Sample]:
    """One contiguous recording; reject rather than reconstruct lost frames."""
    if type(max_gap_ms) is not int or max_gap_ms <= 0:
        raise ValueError("max_gap_ms must be a positive integer")
    samples = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            if len(samples) >= MAX_SAMPLES:
                raise ValueError(f"capture exceeds {MAX_SAMPLES} samples")
            sample = parse_sample(line)
            if samples:
                validate_next(samples[-1], sample, max_gap_ms)
        except ValueError as exc:
            raise ValueError(f"line {number}: {exc}") from exc
        samples.append(sample)
    if len(samples) < WARMUP:
        raise ValueError(f"capture requires at least {WARMUP} samples")
    return samples


def _monitor(max_gap_ms):
    return EdgeSensorMonitor({
        "window_samples": 32, "warmup_samples": WARMUP, "report_every": 1,
        "max_gap_seconds": max_gap_ms / 1000 + 1e-6,
        "flatlines": {"adc_code": {"tolerance": 0, "min_consecutive_samples": PERSISTENCE}},
        "saturation": {"adc_code": {"lower_limit": 0, "upper_limit": 4095,
                                    "min_consecutive_samples": PERSISTENCE}},
        "dropouts": {"adc_code": {"min_recovered_episodes": 3,
                                  "sustained_run_samples": PERSISTENCE}},
    })


def _inject(codes, mode, onset, length):
    """Modify only a copy; keep the actual capture available as control."""
    out = list(codes)
    if mode == "stuck_at":
        out[onset:onset+length] = [codes[onset-1]] * length
    elif mode in ("lower_rail", "upper_rail"):
        out[onset:onset+length] = [0 if mode == "lower_rail" else 4095] * length
    elif mode == "sustained_dropout":
        out[onset:onset+length] = [None] * length
    elif mode == "intermittent_dropout":
        for i in range(onset, onset+length, 2):
            out[i] = None
    else:
        raise ValueError("unknown injection mode")
    return out


def _flags(report):
    diag = report["diagnostics"]
    flat = diag["flatlines"][0]
    sat = diag["saturation"][0]
    dropout = diag["dropouts"][0]
    # Saturation result rail subrecords retain longest run counts.
    return {
        "stuck_at": flat["status"] == "suspected_flatline",
        "lower_rail": sat["lower"]["longest_run"] >= PERSISTENCE,
        "upper_rail": sat["upper"]["longest_run"] >= PERSISTENCE,
        "intermittent_dropout": dropout["intermittent_suspected"],
        "sustained_dropout": dropout["sustained_suspected"],
    }


def _evaluate(samples, codes, max_gap_ms):
    monitor = _monitor(max_gap_ms)
    first = dict.fromkeys(MODES)
    last = None
    reports = 0
    start_ms = samples[0].uptime_ms
    for position, (sample, code) in enumerate(zip(samples, codes)):
        # Offline acquisition-time replay, not host receipt-time latency.
        report = monitor.observe({"adc_code": code}, (sample.uptime_ms-start_ms)/1000)
        if report is not None:
            reports += 1
            for mode, alert in _flags(report).items():
                if alert and first[mode] is None:
                    first[mode] = position
            last = report
    return {"first_alert_positions": first, "report_count": reports, "last_report": last}


def analyze_capture(samples: list[Sample], mode: str | None = None,
                    onset: int = 10, length: int = 8, max_gap_ms: int = 500) -> dict:
    """Report observed symptoms, and optionally paired software injection.

    A detection is attributable to the injected case only if the target
    diagnostic never alerts in the unmodified control or before onset.
    No origin or field-failure ground truth is inferred from the capture.
    """
    if not WARMUP <= len(samples) <= MAX_SAMPLES:
        raise ValueError("invalid capture length")
    if type(max_gap_ms) is not int or max_gap_ms <= 0:
        raise ValueError("max_gap_ms must be a positive integer")
    for previous, current in zip(samples, samples[1:]):
        validate_next(previous, current, max_gap_ms)
    if mode is not None:
        if mode not in MODES:
            raise ValueError("unknown injection mode")
        if (type(onset) is not int or type(length) is not int or onset < WARMUP
                or length < 6 or onset + length >= len(samples)):
            raise ValueError("injection requires warm-up, at least six samples and a recovery sample")
    codes = [sample.adc_code for sample in samples]
    control = _evaluate(samples, codes, max_gap_ms)
    result = {
        "schema_version": 1,
        "capture_origin": "unverified",
        "sample_count": len(samples),
        "first_seq": samples[0].seq,
        "last_seq": samples[-1].seq,
        "acquisition_span_ms": samples[-1].uptime_ms - samples[0].uptime_ms,
        "control": control,
        "software_injection": None,
    }
    if mode is None:
        return result
    injected = _inject(codes, mode, onset, length)
    observed = _evaluate(samples, injected, max_gap_ms)
    alert = observed["first_alert_positions"][mode]
    control_alert = control["first_alert_positions"][mode]
    attributable = control_alert is None and alert is not None and alert >= onset
    result["software_injection"] = {
        "mode": mode, "onset_position": onset, "length_samples": length,
        "changed_samples": sum(a != b for a, b in zip(codes, injected)),
        "target_control_alert": control_alert is not None,
        "target_premature_alert": alert is not None and alert < onset,
        "detected_without_control_alert": attributable,
        "latency_samples": alert - onset if attributable else None,
        "evaluation": observed,
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--inject", choices=MODES)
    parser.add_argument("--onset", type=int, default=10)
    parser.add_argument("--length", type=int, default=8)
    parser.add_argument("--max-gap-ms", type=int, default=500)
    args = parser.parse_args()
    try:
        with args.capture.open(encoding="utf-8") as f:
            samples = load_capture(f, args.max_gap_ms)
        report = analyze_capture(samples, args.inject, args.onset, args.length, args.max_gap_ms)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
