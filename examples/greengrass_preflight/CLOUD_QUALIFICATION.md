# PDM-06E4: owner-authorized cloud delivery evidence kit

**Cloud gate NOT executed.** PDM-06E3 passed in real isolated Nucleus 2.16.1
with mocked outbound MQTT. This kit prepares an actual native model ZIP,
direct prediction oracle, exact disposable topic and subscriber-only
policy example offline. It does not create AWS resources or attach policies.
The optional capture command makes a bounded TLS connection to an existing
AWS IoT ATS endpoint only when explicitly authorized by the operator.
It never publishes, provisions, deletes, or invokes CDK/GDK/AWS CLI.

## Owner approval and scope before any live test

Record the approved account, region, disposable core thing, unique run ID,
component version, budget cap, maximum runtime and teardown owner. Confirm
no shared production device/topic/group is affected. Use an existing
authorized environment or separately review provisioning and cost.
Do not send private keys, certificates or credentials in chat or commit them.
Use a separate short-lived test subscriber certificate with only the exact
client Connect, topicfilter Subscribe and topic Receive permissions.
The generated policy is an example for review, not an applied policy.
Ensure the publisher's IoT policy and component IPC authorization permit
only the intended fixture scope. AWS policy and component authorization
are different layers.

## Offline preparation

From repo root, use trusted locally trained native artifacts and the exact
16–128 row replay CSV (finite numeric model features). Use a fresh random
hex run ID, new output directory, and separate run ID per model.

```bash
uv run --frozen --extra serve python -m examples.greengrass_preflight.cloud_evidence prepare \
  --account 123456789012 --region us-east-1 --thing pdm-disposable-core \
  --run-id 0123456789abcdef --model-dir ./pdm06c-models/anomaly_detection \
  --csv ./device_sensors.csv --output ./pdm-cloud-plan
```

Replace all example scope values with approved values. Outputs include
package ZIP and SHA-256 manifest, plan.json (expected native predictions),
subscriber-policy-example.json and component-configuration-example.json.
The latter is **not** a ready-to-submit deployment request: review it
against the actual component recipe and existing accessControl policy;
merge/reset may otherwise retain broader grants. SensorMonitoring is
disabled for this delivery-only gate; native health already qualified
locally. Use a separately reviewed configuration if collecting health.
The source remains CSV; no remote live protocol enablement.

## Optional authorized observation (not run in CI)

Confirm the account's actual ATS endpoint using an approved account tool
(e.g. aws iot describe-endpoint --endpoint-type iot:Data-ATS --region ...).
Verify the exact generated package digest against the artifact actually
deployed, ensure the device is stopped before capture, clock synchronized,
topic unused, no retained messages or other publishers. Preserve deployment
ID, package hash, version, component logs and device lifecycle evidence.
Do not use the repository's broad deploy/destroy scripts without separate
approval; they can affect stacks and resources beyond this test.

```bash
uv run --frozen --extra serve --extra edge python -m examples.greengrass_preflight.cloud_evidence capture \
  --plan ./pdm-cloud-plan/plan.json --endpoint YOUR_ATS_ENDPOINT \
  --cert /private/subscriber.pem --key /private/subscriber.key --ca /private/AmazonRootCA1.pem \
  --duration 120 --authorize-existing-test --output ./capture.json
```

After SUBACK, start the owner-approved existing test component. Capture
uses a single exact topic, TLS port 8883, clean session, QoS1 and a bounded
5–300 second window. No automatic reconnection is accepted as success;
interruptions, rejected QoS, retained or stale receipts fail the gate.
Stop the test component promptly after the observation, confirm no
unexpected activity, and record resource cleanup/revocation separately.
The tool neither starts nor stops the component itself.

```bash
uv run --frozen --extra serve python -m examples.greengrass_preflight.cloud_evidence verify \
  --plan ./pdm-cloud-plan/plan.json --capture ./capture.json --output ./verified.json
```

Verifier requires complete first replay cycle, exact topic/device/model,
schema, finite values, QoS1 subscriber receipt, fresh ordered unique
timestamps and direct-model parity across all unique captured samples.
Exact repeat payloads with the same timestamp are counted separately
regardless of DUP flag; conflicting timestamp reuse and missing/out-of-order
samples fail this deliberately strict experiment. It does not infer true
MQTT packet identities or guarantee exactly-once delivery. Subscriber
receipt does not independently establish publisher PUBACK. JSON evidence
is not cryptographically authenticated; manually forged input could pass
consistency checks. Review provenance and actual IoT/device logs before
declaring cloud qualification, and record cleanup separately.

Official references:
- https://docs.aws.amazon.com/iot/latest/developerguide/iot-policy-actions.html
- https://docs.aws.amazon.com/iot/latest/developerguide/mqtt.html
- https://docs.aws.amazon.com/greengrass/v2/developerguide/ipc-iot-core-mqtt.html

CI tests only offline verification and fake subscriber contracts. No
cloud credentials, provisioning, connection or actual cloud delivery claim.
