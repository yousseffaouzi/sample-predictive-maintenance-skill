# PDM-06D: local industrial monitoring evidence dashboard

A read-only Flask viewer of the **recorded synthetic** PDM-06C report.
It does not acquire new telemetry, operate equipment, invoke AWS services,
load model files, or claim real failure prediction. Use the existing locked
serve extra. The process listens only on IPv4 loopback with debug disabled.

Download the PDM-06C JSON report artifact from the successful qualification:
https://github.com/yousseffaouzi/sample-predictive-maintenance-skill/actions/runs/47594901943/artifacts/15964865337

Extract pdm06c-live-report.json locally and run from the repository root:

```bash
uv run --frozen --extra serve python -m examples.industrial_dashboard.app --report ./pdm06c-live-report.json
```

Open http://127.0.0.1:8080/ in your browser. Select a device, model and sample.
The chart displays recorded predictions, saved threshold and separate synthetic
stress labels; the evaluation table displays actual held-out and live metrics.
Missing health detail is shown explicitly, not as a normal or healthy state.

Optional --health native-health.json accepts a separate recording with
schema_version: 1, origin: "synthetic", and cases containing device_id,
formulation and events. Each event has sample_index (zero-based original
position) and report (unmodified native EdgeSensorMonitor report). Every case
and native report count must match the prediction recording. The PDM-06C
original JSON artifact contains counts only; its detailed health reports were
logged by CI. PDM-06D qualification uses those authenticated run logs as the
source of the sidecar, not regenerated or fabricated health data.
Restart the process to read a different snapshot. No continuous stream,
authentication or remote hosting in this milestone. Never expose the Flask
development server to a network. Inputs are bounded, schema checked and
HTML-escaped; this is not a signed evidence verifier.
