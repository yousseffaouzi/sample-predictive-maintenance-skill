"""Real trained model inference in the existing edge run loop; local only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]
import pandas as pd

from unittest.mock import patch
with patch.object(sys,"path",[str(ROOT/"edge_component"),*sys.path]):
    from edge_component.main import EdgeInferenceComponent, _build_source
from pdm.base import PDMModel
from examples.industrial_fleet.stress_data import FEATURES,LABEL,LIVE_DEVICES,LIVE_SEED,stress_stream
from examples.industrial_fleet.monitor import config
from examples.industrial_fleet.train_models import metrics
from examples.mqtt_telemetry_simulator.simulate import publish_readings
from examples.industrial_demo.broker import broker


class HealthCapture(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.reports=[]
        self.errors=[]

    def emit(self,record):
        if record.getMessage().startswith("Sensor health: "):
            self.reports.append(json.loads(record.getMessage().split(": ",1)[1]))
        elif "Sensor monitoring failed" in record.getMessage():
            self.errors.append(record.getMessage())


def live_case(model_dir,kind,device,port):
    rows,labels=stress_stream(device,LIVE_SEED,16,5,6)
    model=PDMModel.get_model_class(kind).load(model_dir)
    expected=model.predict(pd.DataFrame(rows)[list(FEATURES)]).predictions
    ready,gate,abort=threading.Event(),threading.Event(),threading.Event()
    predictions=[]
    received=[]
    health=HealthCapture()
    logger=logging.getLogger(EdgeInferenceComponent.__module__)
    with TemporaryDirectory() as directory:
        path=Path(directory)/"source.json"
        path.write_text(json.dumps({"topic":device.topic,"port":port,"max_age_seconds":10}))
        source=_build_source("mqtt",SimpleNamespace(local=True,source_config=path,
                             interval=1,csv_path=None),ROOT)
    start=source.start
    read=source.read

    def checked_start():
        start()
        ready.set()

    def checked_read(timeout):
        row=read(timeout)
        if row is not None:
            i=len(received)
            if i>=len(rows) or row!=rows[i]:
                raise AssertionError("live source payload mismatch")
            received.append(row)
        return row

    source.start=checked_start
    source.read=checked_read
    component=EdgeInferenceComponent(model_dir,source,interval=1,local_mode=True,
                                     monitoring_config=config(device,LIVE_SEED))
    # The existing default local-device ID is not a fleet ID; the test assigns it.
    component.thing_name=device.device_id

    def sink(payload):
        i=len(predictions)
        if i>=len(rows) or payload.get("status")!="success":
            raise AssertionError(f"unexpected prediction payload: {payload}")
        if payload["device_id"]!=device.device_id or payload["formulation"]!=kind:
            raise AssertionError("wrong prediction identity/formulation")
        if not math.isfinite(payload["timestamp"]):
            raise AssertionError("invalid prediction timestamp")
        actual=payload["predictions"]
        reference=expected.iloc[i].to_dict()
        if set(actual)!=set(reference):
            raise AssertionError("prediction schema differs")
        for key,value in reference.items():
            if not math.isfinite(actual[key]) or not math.isclose(actual[key],value,rel_tol=1e-6,abs_tol=1e-8):
                raise AssertionError(f"prediction parity failed {device.device_id}/{kind}/{i}/{key}")
        json.dumps(payload,allow_nan=False)
        predictions.append(actual)
        gate.set()
        if len(predictions)==len(rows):
            component.stop()

    # Capture only the local output sink; model loading, monitoring, predict and run
    # remain the native implementation. No AWS IPC client is created.
    component.publish_prediction=sink

    def paced():
        for row in rows:
            if abort.is_set():
                return
            gate.clear()
            yield row
            if not gate.wait(20):
                raise TimeoutError("edge inference did not acknowledge sample")

    previous_level=logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(health)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(component.run)
            try:
                deadline=time.monotonic()+60
                while not ready.wait(.05):
                    if future.done():
                        future.result()
                        raise AssertionError("edge exited before source ready")
                    if time.monotonic()>deadline:
                        raise TimeoutError("edge source did not start")
                publish_readings(paced(),device.topic,port=port,interval=.001)
                future.result(timeout=30)
            finally:
                abort.set()
                gate.set()
                component.stop()
    finally:
        logger.removeHandler(health)
        logger.setLevel(previous_level)
        source.stop()
    if component.ipc_client is not None:
        raise AssertionError("local fixture unexpectedly created AWS IPC")
    if len(received)!=len(rows) or len(predictions)!=len(rows):
        raise AssertionError("incomplete live inference")
    if health.errors or len(health.reports)!=len(rows)-4 or any(
            r["device_id"]!=device.device_id for r in health.reports):
        raise AssertionError(f"native monitoring output mismatch {len(health.reports)}, {health.errors}")
    for report in health.reports:
        json.dumps(report,allow_nan=False)
    case={"device_id":device.device_id,"equipment":device.equipment,"formulation":kind,
            "samples":len(rows),"prediction_parity":len(predictions),
            "health_reports":len(health.reports),"labels":labels,"predictions":predictions}
    events=[]
    for index,report in enumerate(health.reports,4):
        if report["accepted_since_reset"]!=index+1:
            raise AssertionError("native health sample position mismatch")
        events.append({"sample_index":index,"report":report})
    return case,{"device_id":device.device_id,"formulation":kind,"events":events}


def run(models):
    training=json.loads((models/"training-report.json").read_text())
    cases=[]
    groups=[]
    with broker() as port:
        for kind in ("anomaly_detection","multilabel"):
            for device in LIVE_DEVICES:
                result,group=live_case(models/kind,kind,device,port)
                cases.append(result)
                groups.append(group)
                print(f"PASS trained live model={kind} device={device.device_id} samples={result['samples']}",
                      file=sys.stderr,flush=True)
    live_metrics={}
    for kind in ("anomaly_detection","multilabel"):
        selected=[c for c in cases if c["formulation"]==kind]
        y=[v for c in selected for v in c["labels"]]
        p=[v for c in selected for v in c["predictions"]]
        score,pred=("anomaly_score","is_anomaly") if kind=="anomaly_detection" else (LABEL+"_proba",LABEL+"_pred")
        live_metrics[kind]=metrics(y,[r[pred] for r in p],[r[score] for r in p])
    summary={"model_device_runs":len(cases),"received":sum(c["samples"] for c in cases),
             "prediction_parity":sum(c["prediction_parity"] for c in cases),
             "native_health_reports":sum(c["health_reports"] for c in cases),
             "reload_parity_samples":sum(v["reload_parity_samples"] for v in training["models"].values())}
    # Predeclared synthetic sanity checks only, not field-accuracy acceptance.
    sanity={"classifier_f1_at_least_0_70":training["models"]["multilabel"]["metrics"]["overall"]["f1"]>=.70,
            "anomaly_roc_auc_at_least_0_75":training["models"]["anomaly_detection"]["metrics"]["overall"]["roc_auc"]>=.75}
    report={"schema_version":1,"origin":"synthetic","summary":summary,
            "synthetic_sanity_checks":sanity,"held_out_training_report":training,
            "live_metrics":live_metrics,"cases":cases}
    if summary!={"model_device_runs":8,"received":128,"prediction_parity":128,
                 "native_health_reports":96,"reload_parity_samples":1280} or not all(sanity.values()):
        raise RuntimeError("PDM-06C acceptance failed; inspect actual metrics: "+json.dumps(report))
    return report,{"schema_version":1,"origin":"synthetic","cases":groups}

