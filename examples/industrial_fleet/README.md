# PDM-06B industrial fleet example

Four deterministic illustrative profiles: motor, pump, compressor, conveyor.
Each is a synthetic 24 V DC laboratory measurement chain, not a calibrated
industrial plant. Common electronic features are preserved, with profile-specific
pressure, flow, vibration, torque, belt speed, load or discharge temperature.
No claim is made about physical dynamics or machine failure prediction.

From the repository root:

```bash
python -m examples.industrial_fleet.simulate --seed 42 --scenario normal > normal.jsonl
python -m examples.industrial_fleet.simulate --seed 42 --target pump-01 --scenario stuck_at > fault.jsonl
```

The default fleet contains motor-01, pump-01, compressor-01 and conveyor-01.
Each uses an independent stable seed derived from device identity and the run
seed. A fault is injected into one target; all other devices retain identical
normal readings. Every temporal fault retains the original baseline/recovery.
The offline JSONL envelope contains device ID, equipment and sample index,
with numeric features in a separate object. Run ground truth is on stderr.

For an existing local-only Mosquitto broker:

```bash
uv run --with paho-mqtt==2.1.0 python -m examples.industrial_fleet.simulate --mqtt --target pump-01 --scenario stuck_at --interval 1
```

One publisher and exact topic per device (`pdm/fleet/pump-01` etc.).
MQTT payloads are numeric features only, never the envelope or fault label.
Use one unified CLI process per device; an example in-process FleetMonitor
also routes readings to a separate existing EdgeSensorMonitor per device,
including independent continuity resets. This is not a production fleet
orchestration service. The existing CLI emits its default local-device
identifier; the FleetMonitor report envelope carries the actual fixture device
identity independently. Prediction routing and trained models remain later gates.

The offline test matrix covers four targets x nine scenarios x three seeds,
including all other devices as negative controls. A separate real loopback
MQTT test covers one temporal fault per target and three seeds with all
four streams active. No remote broker, physical equipment, AWS deployment,
production throughput or trained model accuracy is qualified here.
