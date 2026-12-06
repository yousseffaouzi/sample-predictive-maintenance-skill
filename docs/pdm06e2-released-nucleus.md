# PDM-06E2 released-binary alternative

Original source build 5f2746ad4134cb48f375a53c71511b3d47e6bf3d was blocked before Java compilation by HTTP
403 from the Greengrass snapshot Maven repository and HTTP 429 from
repo1.maven.org (run 47599082394). This alternative retains that branch
unchanged and uses the official Greengrass Core 2.16.1 distribution instead.
AWS documents the version-specific distribution URL:
https://docs.aws.amazon.com/greengrass/v2/developerguide/manual-installation.html

The CI verifies the reported version and required class entries, records
the downloaded ZIP, runtime jar and test library SHA-256 hashes, and
compiles only a standalone fixture. Hashes are recorded provenance, not
independently pinned publisher checksums. Test-only dependencies are
explicitly version-pinned from the official Maven Central host; no AWS
snapshot artifacts, Maven build extensions, or product dependency changes.

The existing preparation fixture is unchanged. Each model executes in
a fresh JVM, disposable kernel root and network namespace with only
loopback, as an unprivileged user in a minimal credential-free environment.
The actual installed Python SDK connects to the real released Nucleus
IPC server using its fixture identity. Only the final Java MqttClient
boundary is mocked, as in upstream IPCMqttProxyTest. A denied topic must
not reach that boundary. Exact topic/QoS, 16 direct prediction comparisons
per model, >=12 health reports per model, and graceful stop remain mandatory.
No Nucleus-managed deployment, physical hardware, real IoT Core traffic
or production authorization claim. A dependency/download/isolation error
is an explicit blocker. No result is claimed until CI passes.
