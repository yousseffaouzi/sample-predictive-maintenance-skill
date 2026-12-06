import copy
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from examples.industrial_dashboard.app import create_app,read_json


def metric(tp=1,tn=1,fp=0,fn=0):
    return {"samples":tp+tn+fp+fn,"tp":tp,"tn":tn,"fp":fp,"fn":fn,
            "precision":1.0,"recall":1.0,"f1":1.0,"roc_auc":1.0,
            "average_precision":1.0,"false_positive_rate":0.0}


@pytest.fixture
def data():
    kinds={"anomaly_detection":("anomaly_score","is_anomaly"),
           "multilabel":("label_synthetic_stress_proba","label_synthetic_stress_pred")}
    cases=[{"device_id":"motor-01","equipment":"motor","formulation":k,"samples":2,
            "prediction_parity":2,"health_reports":1,"labels":[0,1],
            "predictions":[{s:.2,f:0},{s:.8,f:1}]} for k,(s,f) in kinds.items()]
    report={"schema_version":1,"origin":"synthetic","cases":cases,
            "summary":{"model_device_runs":2,"received":4,"prediction_parity":4,"native_health_reports":2},
            "held_out_training_report":{"origin":"synthetic","label":"label_synthetic_stress",
                "models":{k:{"threshold":.5,"metrics":{"overall":metric(),"by_equipment":{"motor":metric()}}} for k in kinds}},
            "live_metrics":{k:metric() for k in kinds}}
    native={"schema_version":1,"device_id":"motor-01","window_samples":2,
            "diagnostics":{k:[{"feature":"sensor","status":"recorded_status"}] for k in
                           ("availability","flatlines","saturation","current_loops","dropouts","plausibility")}}
    side={"schema_version":1,"origin":"synthetic",
          "cases":[{"device_id":"motor-01","formulation":k,
                    "events":[{"sample_index":1,"report":copy.deepcopy(native)}]} for k in kinds]}
    return report,side


def test_routes_and_native_detail(data):
    app=create_app(*data)
    c=app.test_client()
    r=c.get("/")
    assert r.status_code==200
    assert b"recorded status" in r.data
    assert b"not a live connection" in r.data
    assert b"no AWS calls" in r.data
    assert b"polyline" in r.data
    assert b"Not reported at this sample" in c.get("/?sample=0").data
    assert b"AutoGluon stress classifier" in c.get("/?model=multilabel").data
    assert c.get("/?device=other").status_code==404
    assert c.get("/?sample=-1").status_code==400
    assert c.get("/?sample=x").status_code==400
    assert c.post("/").status_code==405
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]


def test_missing_health_is_explicit(data):
    r=create_app(data[0]).test_client().get("/")
    assert b"individual statuses unavailable" in r.data
    assert b"recorded status" not in r.data


@pytest.mark.parametrize("mutator",[
    lambda r,s:r.update(origin="physical"),
    lambda r,s:r["cases"].append(r["cases"][0]),
    lambda r,s:r["cases"][0]["labels"].pop(),
    lambda r,s:r["cases"][0]["predictions"][0].update(anomaly_score=float("nan")),
    lambda r,s:r["cases"][0]["predictions"][0].update(is_anomaly=2),
    lambda r,s:r["summary"].update(received=999),
    lambda r,s:r["live_metrics"]["multilabel"].update(tp=0,fn=1),
    lambda r,s:s["cases"][0]["events"][0]["report"].update(device_id="other"),
    lambda r,s:s["cases"][0]["events"].append(s["cases"][0]["events"][0]),
    lambda r,s:s["cases"].pop(),
])
def test_reject_bad_evidence(data,mutator):
    mutator(*data)
    with pytest.raises(ValueError):
        create_app(*data)


def test_untrusted_status_escaped(data):
    data[1]["cases"][0]["events"][0]["report"]["diagnostics"]["flatlines"][0]["status"]="<script>alert(1)</script>"
    r=create_app(*data).test_client().get("/")
    assert b"<script>alert(1)</script>" not in r.data
    assert b"&lt;script&gt;" in r.data


@pytest.mark.parametrize("raw",['{"a":1,"a":2}','{"a":NaN}'])
def test_strict_json(tmp_path,raw):
    path=tmp_path/"report.json"
    path.write_text(raw)
    with pytest.raises(ValueError):
        read_json(path)
