"""Test-only IPC substitute; never included in the component package."""
import inspect
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace

try:
    import awsiot.greengrasscoreipc.clientv2 as sdk
    from awsiot.greengrasscoreipc.model import PublishToIoTCoreRequest
    native=sdk.GreengrassCoreIPCClientV2
    get_sig=inspect.signature(native.get_configuration)
    publish_sig=inspect.signature(native.publish_to_iot_core)
    spec=json.loads(Path(os.environ["PDM_PREFLIGHT_SPEC"]).read_text())
    trace=Path(spec["trace"])

    def record(event):
        with trace.open("a") as f:
            f.write(json.dumps(event,allow_nan=False)+"\n")

    class FixtureIPC:
        def __init__(self):
            self.count=0
            record({"operation":"construct","transport":"mocked_sdk_boundary"})

        def get_configuration(self):
            get_sig.bind(self)
            record({"operation":"get_configuration","mode":spec["mode"]})
            if spec["mode"]=="unavailable":
                raise RuntimeError("injected configuration unavailable")
            if spec["mode"]=="invalid":
                return SimpleNamespace(value={"SensorMonitoring":"invalid"})
            return SimpleNamespace(value=spec["configuration"])

        def publish_to_iot_core(self,*,topic_name,qos,payload):
            publish_sig.bind(self,topic_name=topic_name,qos=qos,payload=payload)
            # Construct the installed SDK request type, without opening a socket.
            request=PublishToIoTCoreRequest(topic_name=topic_name,qos=qos,payload=payload)
            record({"operation":"publish_to_iot_core","topic":request.topic_name,
                    "qos":request.qos,"payload":json.loads(payload)})
            self.count+=1
            if self.count==spec["stop_after"]:
                os.kill(os.getpid(),signal.SIGTERM)

    sdk.GreengrassCoreIPCClientV2=FixtureIPC
except BaseException as exc:
    # Python normally ignores sitecustomize exceptions. Fail closed instead.
    print(f"preflight IPC shim initialization failed: {exc}",file=sys.stderr,flush=True)
    os._exit(91)
