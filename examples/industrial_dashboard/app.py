"""Read-only loopback viewer for recorded PDM-06C synthetic qualification."""
import argparse
import json
import math
from pathlib import Path
import re

from flask import Flask, abort, render_template, request

MAX_BYTES = 8 * 1024 * 1024
MODELS = {"anomaly_detection": ("Isolation Forest", "anomaly_score", "is_anomaly"),
          "multilabel": ("AutoGluon stress classifier", "label_synthetic_stress_proba",
                         "label_synthetic_stress_pred")}
FAMILIES = {"availability":"Availability","flatlines":"Flatline","saturation":"ADC saturation",
            "current_loops":"Current loop","dropouts":"Dropout","plausibility":"Plausibility"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = {}
    for key,value in pairs:
        require(key not in obj, "duplicate JSON key")
        obj[key]=value
    return obj


def read_json(path):
    with Path(path).open("rb") as f:
        raw=f.read(MAX_BYTES+1)
    require(len(raw)<=MAX_BYTES,"report exceeds size limit")
    def reject(value):
        raise ValueError("nonfinite JSON constant")
    return json.loads(raw,object_pairs_hook=unique,parse_constant=reject)


def finite(v):
    try:
        return type(v) in (int,float) and math.isfinite(v)
    except OverflowError:
        return False


def binary(v):
    return finite(v) and v in (0,1)


def valid_id(v):
    return isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}",v) is not None


def validate_metrics(m):
    require(isinstance(m,dict),"invalid metrics")
    for key in ("tp","tn","fp","fn","samples"):
        require(type(m.get(key)) is int and m[key]>=0,"invalid confusion count")
    require(sum(m[k] for k in ("tp","tn","fp","fn"))==m["samples"],"confusion count mismatch")
    for key in ("precision","recall","f1","roc_auc","average_precision","false_positive_rate"):
        v=m.get(key)
        require(finite(v) and 0<=v<=1.000000000001,"invalid metric")
    return m


def validate(report, sidecar=None):
    require(isinstance(report,dict) and report.get("schema_version")==1
            and report.get("origin")=="synthetic","expected PDM-06C synthetic report")
    training=report.get("held_out_training_report")
    require(isinstance(training,dict) and training.get("origin")=="synthetic"
            and training.get("label")=="label_synthetic_stress","invalid training report")
    model_data=training.get("models")
    require(isinstance(model_data,dict) and set(model_data)==set(MODELS),"unexpected model set")
    live=report.get("live_metrics")
    require(isinstance(live,dict) and set(live)==set(MODELS),"missing live metrics")
    for kind,m in model_data.items():
        require(isinstance(m,dict) and finite(m.get("threshold")) and 0<=m["threshold"]<=1,
                "invalid model threshold")
        require(isinstance(m.get("metrics"),dict),"missing model metrics")
        validate_metrics(m["metrics"].get("overall"))
        validate_metrics(live[kind])
        require(isinstance(m["metrics"].get("by_equipment"),dict),"missing equipment metrics")
        for name,metric in m["metrics"]["by_equipment"].items():
            require(valid_id(name),"invalid equipment identity")
            validate_metrics(metric)
    cases=report.get("cases")
    require(isinstance(cases,list) and 1<=len(cases)<=64,"invalid case count")
    index={}
    total=0
    for case in cases:
        require(isinstance(case,dict),"invalid case")
        device,kind=case.get("device_id"),case.get("formulation")
        require(valid_id(device) and isinstance(kind,str) and kind in MODELS
                and valid_id(case.get("equipment")),"invalid case identity")
        key=(device,kind)
        require(key not in index,"duplicate device/model case")
        n=case.get("samples")
        require(type(n) is int and 1<=n<=10000,"invalid sample count")
        total+=n
        require(total<=50000,"too many samples")
        require(case.get("prediction_parity")==n,"prediction parity count mismatch")
        h=case.get("health_reports")
        require(type(h) is int and 0<=h<=n,"invalid health count")
        labels,preds=case.get("labels"),case.get("predictions")
        require(isinstance(labels,list) and isinstance(preds,list) and len(labels)==len(preds)==n,
                "inconsistent timeline length")
        _,score,flag=MODELS[kind]
        for label,pred in zip(labels,preds):
            require(binary(label) and isinstance(pred,dict) and set(pred)=={score,flag}
                    and finite(pred[score]) and 0<=pred[score]<=1 and binary(pred[flag]),
                    "invalid prediction timeline")
        index[key]=case
    summary=report.get("summary")
    require(isinstance(summary,dict) and summary.get("model_device_runs")==len(index)
            and summary.get("received")==total and summary.get("prediction_parity")==total
            and summary.get("native_health_reports")==sum(c["health_reports"] for c in cases),
            "summary count mismatch")
    for kind in MODELS:
        selected=[c for c in cases if c["formulation"]==kind]
        _,_,flag=MODELS[kind]
        counts=dict.fromkeys(("tp","tn","fp","fn"),0)
        for c in selected:
            for label,p in zip(c["labels"],c["predictions"]):
                counts["tp" if label and p[flag] else "fn" if label else
                       "fp" if p[flag] else "tn"]+=1
        require(all(live[kind][k]==v for k,v in counts.items()),"live confusion mismatch")
    health={}
    if sidecar is not None:
        require(isinstance(sidecar,dict) and sidecar.get("schema_version")==1
                and sidecar.get("origin")=="synthetic" and isinstance(sidecar.get("cases"),list),
                "invalid native health sidecar")
        for group in sidecar["cases"]:
            require(isinstance(group,dict),"invalid health group")
            key=(group.get("device_id"),group.get("formulation"))
            require(all(isinstance(v,str) for v in key) and key in index and key not in health,
                    "unknown or duplicate health case")
            events=group.get("events")
            require(isinstance(events,list) and len(events)==index[key]["health_reports"],
                    "native health count mismatch")
            by_sample={}
            for event in events:
                require(isinstance(event,dict),"invalid health event")
                i=event.get("sample_index")
                r=event.get("report")
                require(type(i) is int and 0<=i<index[key]["samples"] and i not in by_sample,
                        "invalid or duplicate health position")
                require(isinstance(r,dict) and r.get("schema_version")==1 and r.get("device_id")==key[0],
                        "native health identity/schema mismatch")
                require(type(r.get("window_samples")) is int and r["window_samples"]>0,
                        "invalid health window")
                d=r.get("diagnostics")
                require(isinstance(d,dict) and set(d)==set(FAMILIES),"invalid diagnostic families")
                for rows in d.values():
                    require(isinstance(rows,list) and len(rows)<=64,"invalid diagnostic rows")
                    for row in rows:
                        require(isinstance(row,dict) and isinstance(row.get("status"),str)
                                and len(row["status"])<=128,"invalid diagnostic status")
                        name=row.get("feature",row.get("rule",""))
                        require(isinstance(name,str) and len(name)<=128,"invalid diagnostic name")
                by_sample[i]=r
            health[key]=by_sample
        require(set(health)==set(index),"incomplete health sidecar")
    return index,health


def chart(case,threshold):
    _,score,_=MODELS[case["formulation"]]
    n=case["samples"]
    x=lambda i: 42+ i*660/max(1,n-1)
    y=lambda v: 190-165*v
    points=" ".join(f"{x(i):.2f},{y(p[score]):.2f}" for i,p in enumerate(case["predictions"]))
    bands=[]
    for i,label in enumerate(case["labels"]):
        if label:
            lo=42 if i==0 else (x(i-1)+x(i))/2
            hi=702 if i==n-1 else (x(i)+x(i+1))/2
            bands.append((round(lo,2),round(hi-lo,2)))
    return {"points":points,"bands":bands,"threshold_y":round(y(threshold),2),
            "ticks":[(v,round(y(v),2)) for v in (0,.25,.5,.75,1)]}


def create_app(report,sidecar=None):
    index,health=validate(report,sidecar)
    app=Flask(__name__)
    devices=sorted({k[0] for k in index})
    @app.after_request
    def secure(response):
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Content-Security-Policy"]="default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        return response

    @app.get("/")
    def dashboard():
        device=request.args.get("device",devices[0])
        models=[k for k in MODELS if (device,k) in index]
        if not models:
            abort(404)
        kind=request.args.get("model",models[0])
        case=index.get((device,kind))
        if case is None:
            abort(404)
        try:
            sample=int(request.args.get("sample",case["samples"]-1))
        except ValueError:
            abort(400)
        if not 0<=sample<case["samples"]:
            abort(400)
        native=health.get((device,kind),{}).get(sample)
        model=report["held_out_training_report"]["models"][kind]
        metric=model["metrics"]["overall"]
        _,score,flag=MODELS[kind]
        return render_template("dashboard.html",devices=devices,device=device,models=models,
            kinds=MODELS,kind=kind,case=case,sample=sample,native=native,
            has_health=(device,kind) in health,families=FAMILIES,
            metric=metric,live=report["live_metrics"][kind],threshold=model["threshold"],
            plot=chart(case,model["threshold"]),selected=case["predictions"][sample],
            score=score,flag=flag,summary=report["summary"],
            equipment_metrics=model["metrics"]["by_equipment"])
    return app


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--health",type=Path,help="optional recorded native-health JSON sidecar")
    p.add_argument("--port",type=int,default=8080)
    a=p.parse_args()
    if not 1024<=a.port<=65535:
        p.error("port must be 1024 to 65535")
    try:
        app=create_app(read_json(a.report),read_json(a.health) if a.health else None)
    except (ValueError,TypeError,KeyError,OSError) as exc:
        p.error(str(exc))
    app.run(host="127.0.0.1",port=a.port,debug=False,use_reloader=False)


if __name__=="__main__":
    main()
