"""Run the complete local synthetic industrial demonstration (no AWS)."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import sys

import pandas as pd
from examples.industrial_fleet.train_models import train_models
from examples.industrial_fleet.stress_data import LIVE_DEVICES,LIVE_SEED,stress_stream
from examples.industrial_demo.live import run as live_run
from examples.greengrass_preflight.prepare import build,sha256
from examples.industrial_dashboard.app import validate,create_app

KINDS=("anomaly_detection","multilabel")


def write_json(path,data):
    with path.open("x",encoding="utf-8") as f:
        json.dump(data,f,indent=2,allow_nan=False)
        f.write("\n")


def check_output(output):
    output=Path(output).resolve()
    if output.exists():
        raise FileExistsError("output directory must be new")
    if not output.parent.is_dir():
        raise ValueError("output parent directory must exist")
    if shutil.which("mosquitto") is None or shutil.which("ss") is None:
        raise RuntimeError("Linux mosquitto and ss (iproute2) required")
    return output


def run(output,time_limit=60):
    if type(time_limit) is not int or not 10<=time_limit<=600:
        raise ValueError("time limit must be 10–600 seconds")
    output=check_output(output)
    output.mkdir(exist_ok=False)
    models=output/"models"
    train_models(models,time_limit)
    report,health=live_run(models)
    index,health_index=validate(report,health)
    assert len(index)==8 and sum(map(len,health_index.values()))==96
    write_json(output/"live-report.json",report)
    write_json(output/"native-health.json",health)
    # A recorded-evidence HTTP view, not a continuous live feed.
    client=create_app(report,health).test_client()
    from urllib.parse import urlencode
    positions=available=0
    for (device,kind),case in index.items():
        for i in range(case["samples"]):
            response=client.get("/?"+urlencode({"device":device,"model":kind,"sample":i}))
            assert response.status_code==200
            assert (b"Native report at sample" in response.data)==(i in health_index[(device,kind)])
            positions+=1
            available+=i in health_index[(device,kind)]
    assert positions==128 and available==96
    rows,_=stress_stream(LIVE_DEVICES[0],LIVE_SEED,16,5,6)
    csv=output/"device_sensors.csv"
    pd.DataFrame(rows).to_csv(csv,index=False)
    packages=output/"packages"
    packages.mkdir()
    archive_summaries={}
    for kind in KINDS:
        manifest=build(models/kind,csv,packages/kind)
        assert sha256(packages/kind/"pdm-inference.zip")==manifest["archive_sha256"]
        archive_summaries[kind]={"sha256":manifest["archive_sha256"],"files":len(manifest["files"])}
    files={p.relative_to(output).as_posix():sha256(p) for p in sorted(output.rglob("*")) if p.is_file()}
    manifest={"schema_version":1,"origin":"synthetic","transport":"real_loopback_mqtt_consumer_paced",
              "label_meaning":"present simulated stress, not future failure",
              "python":sys.version.split()[0],
              "versions":{name:importlib.metadata.version(name) for name in
                          ("paho-mqtt","autogluon.tabular","scikit-learn","flask")},
              "summary":report["summary"],"dashboard_positions":positions,
              "native_health_positions":available,"packages":archive_summaries,
              "cloud_delivery":False,"physical_hardware":False,"nucleus_runtime_in_this_run":False,
              "files":files}
    write_json(output/"demo-manifest.json",manifest)
    return manifest


def verify(output):
    """Verify file inventory and hashes against this unsigned local manifest."""
    output=Path(output).resolve()
    manifest=json.loads((output/"demo-manifest.json").read_text())
    if manifest.get("schema_version")!=1 or manifest.get("origin")!="synthetic":
        raise ValueError("invalid demo manifest")
    expected=manifest["files"]
    actual={}
    for p in output.rglob("*"):
        if p.is_symlink():
            raise ValueError("symlink in evidence bundle")
        if p.is_file() and p!=output/"demo-manifest.json":
            actual[p.relative_to(output).as_posix()]=sha256(p)
    if expected!=actual:
        raise ValueError("demo file inventory/hash mismatch")
    return len(actual)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    r=sub.add_parser("run")
    r.add_argument("--output",type=Path,required=True)
    r.add_argument("--time-limit",type=int,default=60)
    v=sub.add_parser("verify")
    v.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    try:
        if args.command=="run":
            report=run(args.output,args.time_limit)
            print(json.dumps({k:v for k,v in report.items() if k!="files"},indent=2))
        else:
            print(f"Verified {verify(args.output)} local files (unsigned manifest).")
    except (ValueError,RuntimeError,OSError) as exc:
        p.error(str(exc))


if __name__=="__main__":
    main()
