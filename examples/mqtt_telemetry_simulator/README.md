# Synthetic MQTT telemetry simulator (PDM-04B)

An independent optional example of a nominal 24 V DC motor measurement chain.
All values are generated, not acquired from a physical device. The model is
illustrative and is not a validated electrical or mechanical motor model.
There are no changes to installed project dependencies, AWS resources or
model training.

From the repository root, generate matched JSONL runs:

```bash
python -m examples.mqtt_telemetry_simulator.simulate --seed 42 --scenario normal > normal.jsonl
python -m examples.mqtt_telemetry_simulator.simulate --seed 42 --scenario stuck_at > stuck.jsonl
```

Each row contains numeric features only; run provenance is emitted separately
to stderr. Save it with the capture if using it as test evidence. Default 40
samples, zero-based onset 10 and length 8; missing_channel omits temperature
for the entire run. Other fault scenarios change only the target feature
within the configured interval and preserve matched recovery samples.

| Scenario | Injected observation |
| --- | --- |
| normal | Varying numeric measurements, DC power consistent with V x I |
| missing_channel | Temperature omitted throughout |
| stuck_at | ADC held at preceding code |
| lower_rail / upper_rail | ADC code 0 / 4095 |
| loop_low_alarm / loop_high_alarm | Transmitter 3.5 / 22 mA |
| intermittent_dropout | Motor current omitted every other fault sample |
| sustained_dropout | Motor current omitted throughout fault interval |
| power_inconsistency | Power measurement offset by +20 W |

Omitting a feature represents missing telemetry; no null, NaN or string values
are published. Some faults may legitimately trigger several diagnostics.
The thresholds and latencies of actual diagnostic runs are not established
by the generator tests.

## Optional MQTT publishing

Start a local Mosquitto broker restricted to loopback; never expose the
unauthenticated example to a network. Start a subscriber before the publisher.
Use Paho MQTT v2 in an ephemeral environment:

```bash
uv run --no-project --with paho-mqtt==2.1.0 python -m examples.mqtt_telemetry_simulator.simulate --mqtt-topic lab/device1 --interval 1 --scenario stuck_at
```

Messages use QoS 0, are nonretained, and contain no fault labels or metadata.
Publish completion is not proof of subscriber receipt. One topic represents
one simulated device. The source acquisition implementation is a separate
PDM-04A contribution; this example can also be used with any compatible local
subscriber. Real end-to-end diagnostic qualification is a separate gate.
