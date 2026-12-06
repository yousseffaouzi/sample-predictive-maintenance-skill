"""Offline qualification using actual models and a fake subscriber, NEVER AWS."""
import copy
from concurrent.futures import Future
import hashlib
import importlib.metadata
import inspect
import json
from pathlib import Path
import sys
import threading
import time
import zipfile
import argparse

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import pandas as pd
from awscrt import mqtt
from awsiot import mqtt_connection_builder
from pdm.base import PDMModel
from examples.greengrass_preflight import cloud_evidence as e
from examples.greengrass_preflight.prepare import sha256
from examples.industrial_fleet.stress_data import stress_stream,LIVE_DEVICES,LIVE_SEED


def done(value):
    f=Future()
    f.set_result(value)
    return f


def qualify(models,out):
    out.mkdir(parents=True,exist_ok=False)
    # Verify the real installed SDK API without instantiating a live client.
    inspect.signature(mqtt.Connection.subscribe).bind(None,topic="fixture",qos=mqtt.QoS.AT_LEAST_ONCE,callback=lambda:None)
    inspect.signature(mqtt_connection_builder.mtls_from_path).bind(
        endpoint="fixture",port=8883,cert_filepath="unused",pri_key_filepath="unused",
        ca_filepath="unused",client_id="fixture",clean_session=True,keep_alive_secs=30,
        on_connection_interrupted=lambda:None)
    results=[]
    for j,kind in enumerate(("anomaly_detection","multilabel")):
        rows,_=stress_stream(LIVE_DEVICES[0],LIVE_SEED,16,5,6)
        csv=out/f"{kind}.csv"
        pd.DataFrame(rows).to_csv(csv,index=False)
        directory=out/kind
        s=e.scope("123456789012","us-east-1","pdm-offline-fixture",f"{j+1:016x}")
        e.prepare(models/kind,csv,directory,s)
        plan=e.load(directory/"plan.json")
        archive=directory/"package/pdm-inference.zip"
        assert sha256(archive)==plan["archive_sha256"]
        manifest=e.load(directory/"package/manifest.json")
        with zipfile.ZipFile(archive) as z:
            assert set(z.namelist())==set(manifest["files"])
            assert all(hashlib.sha256(z.read(n)).hexdigest()==d for n,d in manifest["files"].items())
            frame=pd.read_csv(z.open("data/device_sensors.csv"))
        model=PDMModel.get_model_class(kind).load(models/kind)
        expected=json.loads(model.predict(frame[list(model.feature_names)]).predictions.to_json(orient="records",double_precision=15))
        assert expected==plan["expected"]
        assert len(expected)==16
        calls=[]
        class FakeConnection:
            def connect(self):
                calls.append("connect")
                return done({})
            def subscribe(self,*,topic,qos,callback):
                calls.append("subscribe")
                self.callback=callback
                assert topic==s["topic"] and qos==mqtt.QoS.AT_LEAST_ONCE
                return done({"topic":topic,"qos":qos}),1
            def disconnect(self):
                calls.append("disconnect")
                return done({})
        connection=FakeConnection()
        class ReplayStop:
            def set(self):
                raise AssertionError("unexpected fake capture stop")
            def wait(self,duration):
                for i,row in enumerate(expected*2):
                    payload=json.dumps({"device_id":s["thing"],"status":"success","formulation":kind,
                                        "timestamp":time.time(),"predictions":row}).encode()
                    connection.callback(s["topic"],payload,False,mqtt.QoS.AT_LEAST_ONCE,False)
                    if i==7:
                        connection.callback(s["topic"],payload,False,mqtt.QoS.AT_LEAST_ONCE,False)
        capture=e.collect(connection,mqtt.QoS.AT_LEAST_ONCE,plan,
            "offlinefixture-ats.iot.us-east-1.amazonaws.com",5,ReplayStop(),threading.Event())
        assert calls==["connect","subscribe","disconnect"]
        result=e.verify(plan,capture)
        assert result["unique_predictions"]==32 and result["exact_payload_duplicates"]==1
        assert result["complete_cycles"]==2
        assert not result["cloud_authenticity_independently_verified"]
        bad=copy.deepcopy(capture)
        bad["messages"][0]["retain"]=True
        try:
            e.verify(plan,bad)
        except ValueError:
            pass
        else:
            raise AssertionError("retained message accepted")
        # Do not export fake raw capture as owner/cloud evidence.
        results.append({"formulation":kind,"archive_sha256":plan["archive_sha256"],
                        "archive_files":len(manifest["files"]),"oracle_rows":16,
                        "simulated_receipt_parity":32,"simulated_duplicates":1,
                        "retained_rejected":True})
        print(f"PASS OFFLINE_CLOUD_KIT {kind} oracle=16 parity=32 duplicate=1",flush=True)
    report={"schema_version":1,"origin":"synthetic","transport":"fake_subscriber_no_network",
            "aws_sdk_version":importlib.metadata.version("awsiotsdk"),
            "actual_cloud_delivery":False,"models":results}
    (out/"offline-qualification.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--models",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    qualify(a.models,a.output)
