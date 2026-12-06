# PDM-06F: reproducible local industrial predictive maintenance demonstrator

## Scope
This is a local synthetic engineering demonstration, not a commercial
production deployment, physical failure prediction or live cloud system.
It runs the existing trained models, real loopback MQTT acquisition,
native edge inference and electronic diagnostics, recorded-evidence
dashboard validation and package builder in one workflow. The separate
Modbus TCP, OPC UA, multi-device fault benchmark and official Nucleus
qualification remain independent evidence, not rerun by this entry point.

## Quick start (Linux)
Requires Python 3.12, uv, Mosquitto and iproute2 (ss). Use a disposable local
environment; do not use a production broker. The command creates its own
loopback-only broker with an ephemeral port and closes it when finished.
No AWS credentials, AWS API calls or cloud resources are used. Dependency
installation may download public packages before execution.

```bash
sudo apt-get install mosquitto iproute2 libgomp1
uv sync --frozen --extra serve
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 \
  uv run --frozen --extra serve --with paho-mqtt==2.1.0 \
  python -m examples.industrial_demo.run run --output ./pdm-demo
```

Use a new output directory (parent must exist). The run retrains Isolation
Forest and AutoGluon, with predetermined device/seed-separated synthetic
splits (2880 train, 640 held-out), 1280 save/reload comparisons, 8 live
model/device experiments and 128 actual broker readings/predictions.
It preserves 96 native health reports with original sample positions.
The two previously declared synthetic sanity gates remain mandatory.
Scores may vary with training runtime/platform; this is reproducibility
of procedure, not bitwise reproducible ML.

```bash
uv run --frozen --extra serve --with paho-mqtt==2.1.0 \
  python -m examples.industrial_demo.run verify --output ./pdm-demo
uv run --frozen --extra serve python -m examples.industrial_dashboard.app \
  --report ./pdm-demo/live-report.json --health ./pdm-demo/native-health.json
```

Open http://127.0.0.1:8080/. Select device, model and sample. The first four
samples in each case have no report because the monitor is warming up.
The dashboard is historical, not a streaming control panel. The demo
manifest lists every generated file other than itself, with SHA-256
hashes. It checks consistency, not signatures or source authenticity.
Do not load models from untrusted sources. Do not edit the output before
verification. If a run fails, the partial output is not a passing bundle;
use another new directory for retry.

## Outputs
- models/: actual native model files and training-report.json.
- live-report.json: actual model predictions, separate labels, metrics.
- native-health.json: native health reports matched to sample positions.
- device_sensors.csv: a separate deterministic replay input for packaging.
- packages/: both local model archives and integrity manifests.
- demo-manifest.json: final counts, versions, hashes and explicit limitations.

ML labels represent simulated present stress, not future failure. The
native diagnostics detect sensor signal faults, not validated hardware
faults. Both types of evidence remain separate. MQTT is consumer-paced,
not throughput or delivery-guarantee benchmarking.

## Historical qualification references
See EVIDENCE.md for the separately qualified protocols, fleet, dashboard,
real Nucleus and offline cloud evidence kit. For an authorized cloud
experiment consult ../greengrass_preflight/CLOUD_QUALIFICATION.md.
Physical ESP32/PLC validation, actual IoT Core delivery, production
security and upstream review remain separate gates.
