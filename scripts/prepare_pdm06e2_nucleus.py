"""Prepare actual trained-model artifacts for an isolated real Nucleus IPC test."""
import argparse
import json
from pathlib import Path
import os
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import pandas as pd
import yaml
from pdm.base import PDMModel
from examples.greengrass_preflight.prepare import build,sha256
from examples.industrial_fleet.stress_data import stress_stream,LIVE_DEVICES,LIVE_SEED
from examples.industrial_fleet.monitor import config


def prepare(models,output):
    output=output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    rows,_=stress_stream(LIVE_DEVICES[0],LIVE_SEED,16,5,6)
    for kind in ("anomaly_detection","multilabel"):
        directory=output/kind
        directory.mkdir()
        csv=directory/"input.csv"
        pd.DataFrame(rows).to_csv(csv,index=False)
        model_dir=models.resolve()/kind
        package=directory/"package"
        manifest=build(model_dir,csv,package)
        archive=package/"pdm-inference.zip"
        assert sha256(archive)==manifest["archive_sha256"]
        assert sha256(package/"recipe.yaml")==manifest["recipe_sha256"]
        artifacts=directory/"artifacts"
        extracted=artifacts/"pdm-inference"
        extracted.mkdir(parents=True)
        with zipfile.ZipFile(archive) as z:
            assert set(z.namelist())==set(manifest["files"])
            assert all(not Path(n).is_absolute() and ".." not in Path(n).parts for n in z.namelist())
            z.extractall(extracted)
        assert all(sha256(extracted/n)==v for n,v in manifest["files"].items())
        recipe=yaml.safe_load((package/"recipe.yaml").read_text())
        lifecycle=recipe["Manifests"][0]["Lifecycle"]
        venv=directory/"venv"
        def render(script):
            return (script.replace("/home/ggc_user/.venv",str(venv))
                    .replace("{artifacts:decompressedPath}",str(artifacts))
                    .replace("{configuration:/SensorSource}","csv")
                    .replace("{configuration:/InferenceIntervalSeconds}","0.25"))
        env={k:v for k,v in os.environ.items() if not k.startswith(("AWS_","AMAZON_","SVCUID","PYTHONPATH"))}
        env["AWS_EC2_METADATA_DISABLED"]="true"
        result=subprocess.run(["sh","-c",render(lifecycle["install"]["Script"])],
                              cwd=directory,env=env,text=True,capture_output=True,timeout=1000)
        (directory/"install.log").write_text(result.stdout+"\n"+result.stderr)
        if result.returncode:
            raise RuntimeError(result.stderr[-4000:])
        model=PDMModel.get_model_class(kind).load(model_dir)
        expected=model.predict(pd.read_csv(extracted/"data/device_sensors.csv")).predictions
        (directory/"expected.json").write_text(expected.to_json(orient="records",double_precision=15))
        topic=f"things/pdm-nucleus-fixture/pdm/{kind}/predictions"
        monitor=config(LIVE_DEVICES[0],LIVE_SEED)
        # Exact topic scope for this disposable component; no cloud provisioning.
        cfg={"services":{"main":{"dependencies":["ServiceName"]},"ServiceName":{
            "configuration":{"PredictionTopic":topic,"SensorMonitoring":monitor,
                "accessControl":{"aws.greengrass.ipc.mqttproxy":{"pdm-fixture:publish:1":{
                    "policyDescription":"Disposable exact topic only",
                    "operations":["aws.greengrass#PublishToIoTCore"],"resources":[topic]}}}}}}}
        (directory/"kernel-config.json").write_text(json.dumps(cfg,indent=2))
        (directory/"run.sh").write_text(render(lifecycle["run"]["Script"]))
        (directory/"probe.py").write_text(
            'from awsiot.greengrasscoreipc.clientv2 import GreengrassCoreIPCClientV2\n'
            'from awsiot.greengrasscoreipc.model import UnauthorizedError\n'
            'client = GreengrassCoreIPCClientV2()\n'
            'try:\n'
            '    client.publish_to_iot_core(topic_name="things/forbidden/pdm/predictions", qos="1", payload=b"forbidden")\n'
            'except UnauthorizedError:\n'
            '    print("PASS real IPC unauthorized topic rejected", flush=True)\n'
            'else:\n'
            '    raise AssertionError("forbidden topic accepted")\n'
            'finally:\n'
            '    client.close()\n')
        print(f"Prepared {kind}: {len(manifest['files'])} verified files",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--models",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    prepare(a.models,a.output)
