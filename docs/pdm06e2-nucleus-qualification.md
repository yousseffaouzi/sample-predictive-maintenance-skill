# PDM-06E2: real Nucleus IPC gate (test-only branch)

Product source locked at 7c0c8b1da7338fa7a44069a7abf879759299923c. Public Greengrass Nucleus source pinned
to v2.16.1 commit 6d85c4ef51c895eae9a4fcbd8a199a8d74a7c684.
Uses its existing IPCMqttProxyTest integration pattern (real Kernel,
real IPC socket, real authentication and authorization, Java MqttClient
mock at the outgoing cloud boundary). No modifications to Nucleus
production code and no Python IPC substitution. The Java test launches the
actual extracted component's rendered run shell as a child process using
the Nucleus fixture service token and domain socket. This is **not** a
Nucleus-managed deployment or component lifecycle installation; recipe
install is separately exercised before the test, and path/interval
substitution is test-only. The exact allowed topic is test configuration,
not production recipe access-control qualification.

The runtime test is executed with Maven offline and a new Linux network
namespace containing only loopback, under the unprivileged runner user
and a minimal environment. Downloads and training occur beforehand.
No AWS credentials, account provisioning, IoT Core traffic, or cloud
resources are required. Failure to create the network namespace is a
test blocker, not grounds to relax isolation.

Predeclared gates per model: native SDK connection, configuration read,
16 prediction payloads through the real Nucleus MQTT proxy matching direct
inference, exact test topic and QoS, >=12 native sensor reports, unauthorized
topic rejected before reaching mock, SIGTERM exit 0. Additional cycle
samples before shutdown, if any, are checked against the replay oracle.
Actual count and status only after successful tests.

References:
- https://github.com/aws-greengrass/aws-greengrass-nucleus/blob/v2.16.1/src/integrationtests/java/com/aws/greengrass/integrationtests/ipc/IPCMqttProxyTest.java
- https://github.com/aws-greengrass/aws-greengrass-nucleus/blob/v2.16.1/DEVELOPING.md
- https://docs.aws.amazon.com/greengrass/v2/developerguide/ipc-iot-core-mqtt.html

Remaining gates: true Nucleus-managed deployment, actual cloud MQTT delivery
and acknowledgements, real device and production permissions. No claims of
physical sensor accuracy or deployed cloud integration.
