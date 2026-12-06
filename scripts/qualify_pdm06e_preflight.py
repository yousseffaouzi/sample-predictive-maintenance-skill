"""Qualify extracted real model packages and recipe shell with mocked IPC."""
import argparse
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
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


def environment():
    env={k:v for k,v in os.environ.items() if not k.startswith(("AWS_","AMAZON_","SVCUID","PYTHONPATH"))}
    env.update(AWS_EC2_METADATA_DISABLED="true",AWS_IOT_THING_NAME="pdm-preflight-device",
               OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="2",MKL_NUM_THREADS="2")
    return env


def run_shell(script,env,log,timeout=600,expect_success=True):
    result=subprocess.run(["sh","-c",script],env=env,cwd=log.parent,
                          capture_output=True,text=True,timeout=timeout)
    log.write_text(result.stdout+"\n--- STDERR ---\n"+result.stderr)
    if expect_success and result.returncode!=0:
        raise AssertionError(f"lifecycle failed ({result.returncode}): {log}\n{result.stderr[-4000:]}")
    if not expect_success and result.returncode==0:
        raise AssertionError("invalid configuration unexpectedly succeeded")
    return result


def render(script,artifacts,venv):
    return (script.replace("/home/ggc_user/.venv",str(venv))
            .replace("{artifacts:decompressedPath}",str(artifacts))
            .replace("{configuration:/SensorSource}","csv")
            .replace("{configuration:/InferenceIntervalSeconds}","0.05"))


def case(kind,model_dir,output):
    case_dir=output/kind
    case_dir.mkdir()
    rows,_=stress_stream(LIVE_DEVICES[0],LIVE_SEED,16,5,6)
    csv=case_dir/"input.csv"
    pd.DataFrame(rows).to_csv(csv,index=False)
    package=case_dir/"package"
    manifest=build(model_dir,csv,package)
    archive=package/"pdm-inference.zip"
    assert sha256(archive)==manifest["archive_sha256"]
    assert sha256(package/"recipe.yaml")==manifest["recipe_sha256"]
    extracted=case_dir/"artifacts"/"pdm-inference"
    extracted.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist())==set(manifest["files"])
        assert all(not Path(n).is_absolute() and ".." not in Path(n).parts for n in z.namelist())
        z.extractall(extracted)
    assert all(sha256(extracted/n)==digest for n,digest in manifest["files"].items())
    requirements=(extracted/"requirements.txt").read_text()
    assert "awsiotsdk==" in requirements and "--hash=sha256:" in requirements
    assert ("autogluon-tabular==" in requirements)==(kind=="multilabel")
    recipe=yaml.safe_load((package/"recipe.yaml").read_text())
    lifecycle=recipe["Manifests"][0]["Lifecycle"]
    venv=case_dir/"venv"
    install=render(lifecycle["install"]["Script"],extracted.parent,venv)
    env=environment()
    run_shell(install,env,case_dir/"install.log",timeout=1000)
    py=venv/"bin/python"
    version=subprocess.check_output([str(py),"-c",
       "import sys; print('%d.%d' % sys.version_info[:2])"],env=env,text=True).strip()
    assert version==manifest["python_version"]
    sdk_version=subprocess.check_output([str(py),"-c",
        "from importlib.metadata import version; print(version('awsiotsdk'))"],env=env,text=True).strip()
    assert sdk_version
    # Direct reference on precisely the extracted CSV's feature values.
    model=PDMModel.get_model_class(kind).load(model_dir)
    reference=model.predict(pd.read_csv(extracted/"data/device_sensors.csv")).predictions
    cmd=render(lifecycle["run"]["Script"],extracted.parent,venv)
    assert "--local" not in cmd and "exec " in cmd
    settings=config(LIVE_DEVICES[0],LIVE_SEED)
    settings["max_gap_seconds"]=10
    topic="things/pdm-preflight-device/pdm/custom-predictions"
    outcome={}
    for mode,count in (("configured",16),("unavailable",3),("invalid",0)):
        trace=case_dir/f"{mode}.jsonl"
        spec=case_dir/f"{mode}-spec.json"
        spec.write_text(json.dumps({"mode":mode,"trace":str(trace),"stop_after":count,
                                    "configuration":{"PredictionTopic":topic,"SensorMonitoring":settings}}))
        runtime_env=env|{"PYTHONPATH":str(ROOT/"fixtures/pdm06e/ipc_shim"),
                         "PDM_PREFLIGHT_SPEC":str(spec)}
        result=run_shell(cmd,runtime_env,case_dir/f"{mode}.log",timeout=120,
                         expect_success=mode!="invalid")
        events=[json.loads(line) for line in trace.read_text().splitlines()]
        assert events[0]=={"operation":"construct","transport":"mocked_sdk_boundary"}
        assert events[1]["operation"]=="get_configuration"
        publications=events[2:]
        assert len(publications)==count
        reports=[]
        for line in result.stderr.splitlines():
            if "Sensor health: " in line:
                reports.append(json.loads(line.split("Sensor health: ",1)[1]))
        assert len(reports)==(12 if mode=="configured" else 0)
        assert all(r["device_id"]=="pdm-preflight-device" for r in reports)
        for i,event in enumerate(publications):
            assert event["operation"]=="publish_to_iot_core" and event["qos"]=="1"
            assert event["topic"]==(topic if mode=="configured" else
                                   "things/pdm-preflight-device/pdm/predictions")
            payload=event["payload"]
            assert payload["status"]=="success" and payload["device_id"]=="pdm-preflight-device"
            assert payload["formulation"]==kind and math.isfinite(payload["timestamp"])
            actual=payload["predictions"]
            expected=reference.iloc[i].to_dict()
            assert set(actual)==set(expected)
            assert all(math.isclose(actual[k],v,rel_tol=1e-6,abs_tol=1e-8) for k,v in expected.items())
        if mode=="invalid":
            assert "SensorMonitoring must be a configuration object" in result.stderr
            assert "Inference loop started" not in result.stderr
        else:
            assert "Received signal" in result.stderr and "Inference loop stopped" in result.stderr
            if mode=="unavailable":
                assert "Could not read component configuration" in result.stderr
        outcome[mode]={"publications":count,"native_health_reports":len(reports),
                       "exit_code":result.returncode}
    # Exercise the actual install shell on the real venv with deliberately
    # incompatible recorded Python version; fail before pip.
    version_file=extracted/"python-version.txt"
    original=version_file.read_text()
    try:
        version_file.write_text("0.0\n")
        mismatch=run_shell(install,env,case_dir/"python-mismatch.log",timeout=30,expect_success=False)
        assert "!= training Python" in mismatch.stderr
    finally:
        version_file.write_text(original)
    result={"formulation":kind,"archive_sha256":manifest["archive_sha256"],
            "archive_files":len(manifest["files"]),"python_version":version,
            "sdk_version":sdk_version,"extras":manifest["extras"],"cases":outcome,
            "python_mismatch_rejected":True}
    print(json.dumps(result),flush=True)
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--models",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    out=a.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    cases=[case(k,a.models.resolve()/k,out) for k in ("anomaly_detection","multilabel")]
    summary={"packages":len(cases),"configured_predictions":sum(c["cases"]["configured"]["publications"] for c in cases),
             "fallback_predictions":sum(c["cases"]["unavailable"]["publications"] for c in cases),
             "native_health_reports":sum(c["cases"]["configured"]["native_health_reports"] for c in cases),
             "invalid_configuration_rejected":sum(c["cases"]["invalid"]["exit_code"]!=0 for c in cases),
             "python_mismatch_rejected":sum(c["python_mismatch_rejected"] for c in cases)}
    assert summary=={"packages":2,"configured_predictions":32,"fallback_predictions":6,
                     "native_health_reports":24,"invalid_configuration_rejected":2,"python_mismatch_rejected":2}
    report={"schema_version":1,"origin":"synthetic","transport":"mocked_ipc_not_nucleus",
            "summary":summary,"cases":cases}
    (out/"preflight-report.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(summary,indent=2),flush=True)


if __name__=="__main__":
    main()
