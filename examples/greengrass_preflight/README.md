# PDM-06E1: offline Greengrass edge package preflight

This gate does not provision or deploy AWS resources. It stages the existing
component, its Python package, one trusted trained model, a CSV and the exact
locked edge requirements selected by the native exporter. The ZIP layout
matches the paths the existing recipe expects after extraction. A SHA-256
manifest describes the archive, recipe and every file. It is not a GDK build,
signature, or proof of deployed Greengrass operation.

From the repository root (with a previously trained model and matching CSV):

```bash
uv run --frozen --extra serve python -m examples.greengrass_preflight.prepare \
  --model-dir ./pdm06c-models/anomaly_detection --csv ./device_sensors.csv \
  --output ./pdm06e-package
```

Use a new output directory. Do not load model artifacts from untrusted sources.
This command never calls scripts/deploy_edge.sh (even its dry run requires AWS
credentials and deployed stacks). No cloud credentials needed.

The existing recipe remains CSV-only, with its original IoT Core prediction
topic and disabled-by-default monitoring configuration. Live MQTT, Modbus and
OPC UA remain local-only. The install lifecycle now fails immediately on
Python-version mismatch or another failed command; the run lifecycle uses
exec so the Python process receives stop signals directly.

CI separately trains native models, creates both artifacts, unpacks them,
installs locked requirements into fresh disposable virtual environments using
the recipe's install script, and runs the recipe's non-local CSV inference
script with an explicitly mocked IPC transport. It checks SDK API signatures,
the exact topic, QoS, configuration handling, direct model parity, native
health logs and SIGTERM exit. Only fixture paths and the accelerated interval
are substituted; no production deployment is attempted. The fixture does not
exercise a real Greengrass Nucleus or real IoT Core acknowledgements.

Remaining gate: on a disposable, explicitly authorized Greengrass device,
qualify real Nucleus deployment, configuration interpolation, IPC identity and
permissions, cloud delivery/acknowledgement, restart and cleanup. See official
AWS local development/deployment docs:
https://docs.aws.amazon.com/greengrass/v2/developerguide/create-first-component.html
https://docs.aws.amazon.com/greengrass/v2/developerguide/ipc-iot-core-mqtt.html
Do not run cloud deployment or teardown without owner-approved account,
region, device scope, cost limit and cleanup plan.
