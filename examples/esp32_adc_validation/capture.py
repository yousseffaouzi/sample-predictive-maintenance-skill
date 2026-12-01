"""Capture firmware JSON lines over USB serial (optional pyserial dependency).

This utility never overwrites an existing capture. Partial recordings are
retained on failure, and must not be treated as completed evidence.
"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import time

from examples.esp32_adc_validation.analyze import (
    MAX_SAMPLES, WARMUP, parse_sample, validate_next,
)


def capture_stream(serial_port, output, count: int, startup_timeout: float = 15,
                   max_gap_ms: int = 500):
    if type(count) is not int or not WARMUP <= count <= MAX_SAMPLES:
        raise ValueError(f"samples must be between {WARMUP} and {MAX_SAMPLES}")
    previous = None
    accepted = 0
    deadline = time.monotonic() + startup_timeout
    while accepted < count:
        raw = serial_port.readline(512)
        if previous is None and time.monotonic() > deadline:
            raise TimeoutError("no valid firmware sample before startup deadline")
        if not raw:
            if previous is not None:
                raise TimeoutError("serial timeout after capture started")
            continue
        try:
            if not raw.endswith(b"\n"):
                raise ValueError("incomplete serial line")
            sample = parse_sample(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            if previous is None:
                # Allow bootloader noise before the first complete record.
                continue
            raise ValueError("invalid serial record after capture started")
        if previous is not None:
            validate_next(previous, sample, max_gap_ms)
        output.write(json.dumps({"schema_version": 1, **asdict(sample)}) + "\n")
        output.flush()
        previous = sample
        accepted += 1
    return accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=120)
    args = parser.parse_args()
    if not WARMUP <= args.samples <= MAX_SAMPLES:
        parser.error(f"samples must be between {WARMUP} and {MAX_SAMPLES}")
    try:
        import serial
    except ImportError:
        parser.error("install optional pyserial in your local capture environment")
    try:
        with args.output.open("x", encoding="utf-8") as output:
            with serial.Serial(args.port, 115200, timeout=2) as port:
                count = capture_stream(port, output, args.samples)
    except (OSError, ValueError, TimeoutError) as exc:
        parser.exit(1, f"Capture failed (any partial output is not completed evidence): {exc}\n")
    print(f"Captured {count} contiguous samples to {args.output}")


if __name__ == "__main__":
    main()
