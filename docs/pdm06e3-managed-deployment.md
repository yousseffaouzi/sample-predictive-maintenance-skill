# PDM-06E3 local managed deployment qualification

Qualified E2 baseline 7225fc3cafce184d7ac0e490f0e54fca12651d60: 33 real IPC predictions and two denied
topics with official Nucleus 2.16.1; outbound MQTT mocked. Product candidate
7c0c8b1da7338fa7a44069a7abf879759299923c remains unchanged.

The new fixture uses the actual Nucleus local deployment queue, recipe
resolver, component store and lifecycle manager. It stages each trusted
model ZIP from the qualified preparation tool in the normal local artifact
directory, preserves artifact and configuration interpolation in lifecycle
scripts, and changes only test component identity, local artifact URI,
fixture venv path, accelerated interval and exact topic configuration.
The installation reuses the separately prepared locked venv; pip is
explicitly offline. It is not a fresh offline wheel installation test.
The real Nucleus should copy and unarchive the ZIP, interpolate lifecycle
variables, execute install and run, supply the IPC token and publish through
the real SDK. It must report local deployment SUCCEEDED, complete 16 parity
checks per run in two start/stop cycles, stop publishing while FINISHED,
emit >=24 health logs per model, and report successful local removal.
Extra replay publications must also match the oracle. The component is
not launched manually by Java. The deployment request is submitted via the
internal local queue, not Greengrass CLI IPC.

The approved outgoing Java MQTT client mock is retained. No cloud traffic
or credentials. Network namespace only loopback; no isolation relaxation.
Actual AWS IoT delivery, cloud deployment and production permissions remain
unqualified. The full recipe uses CSV; live protocols remain local-only.
All planned counts are targets until the workflow succeeds.

## Fixture correction
Run 47600666885 deployed the Isolation Forest component successfully but
its first captured prediction had an empty device_id. Nucleus obtains the
AWS_IOT_THING_NAME process environment from system.thingName, overriding
the inherited launcher environment. Set the disposable system identity
in the native configuration and assert the device is not configured to
talk to the cloud before and after kernel launch. No credentials, endpoints
or certificates supplied. Keep the original identity parity assertion.
Preserve component logs even on failure. Product source unchanged.

## Native logging correction
Run 47602750152 passed the identity gate and both Isolation Forest
prediction/stop cycles but failed because the component log did not exist.
Upstream LogManagerHelper only writes a component file when the log store
is FILE; the embedded Kernel integration defaults can use CONSOLE.
Explicitly configure Nucleus logging.outputType=FILE, format=JSON, INFO,
large enough file limits, and assert the effective logger settings. Read
its actual component store name and require it to be within the disposable
root. Decode the native JSON log message and health report; verify schema,
identity, diagnostic families and >=24 reports, plus two configuration
reads, CSV loads and graceful stop messages. Preserve the original log and
parsed report. No product changes or relaxed acceptance checks.
