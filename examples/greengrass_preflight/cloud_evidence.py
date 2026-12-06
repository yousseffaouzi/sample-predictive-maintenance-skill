"""Owner-run cloud delivery evidence kit; offline plan/verify, opt-in subscribe only."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import threading
import time

LIMIT=8*1024*1024
MAX_MESSAGES=512
SCHEMAS={"anomaly_detection":{"anomaly_score","is_anomaly"},
         "multilabel":{"label_synthetic_stress_proba","label_synthetic_stress_pred"}}


def require(ok,message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result={}
    for key,value in pairs:
        require(key not in result,"duplicate JSON key")
        result[key]=value
    return result


def strict_json(raw):
    def reject(value):
        raise ValueError("nonfinite JSON constant")
    return json.loads(raw,object_pairs_hook=unique,parse_constant=reject)


def load(path):
    with Path(path).open("rb") as f:
        raw=f.read(LIMIT+1)
    require(len(raw)<=LIMIT,"evidence exceeds size limit")
    return strict_json(raw)


def write(path,value):
    with Path(path).open("x",encoding="utf-8") as f:
        json.dump(value,f,indent=2,allow_nan=False)
        f.write("\n")


def finite(value):
    try:
        return type(value) in (int,float) and math.isfinite(value)
    except OverflowError:
        return False


def match(value,pattern):
    return isinstance(value,str) and re.fullmatch(pattern,value) is not None


def scope(account,region,thing,run_id):
    require(match(account,r"[0-9]{12}"),"invalid AWS account ID")
    require(match(region,r"[a-z]{2}-[a-z]+-[0-9]+"),"commercial AWS region required")
    require(match(thing,r"[A-Za-z0-9_-]{1,64}"),"invalid fixture thing")
    require(match(run_id,r"[a-f0-9]{16,32}"),"unique 16–32 character hex run ID required")
    return {"account":account,"region":region,"thing":thing,"run_id":run_id,
            "topic":f"things/{thing}/pdm/qualification/{run_id}","client_id":f"pdm-q-{run_id}"}


def policy(s):
    root=f"arn:aws:iot:{s['region']}:{s['account']}"
    return {"Version":"2012-10-17","Statement":[
        {"Effect":"Allow","Action":"iot:Connect","Resource":root+":client/"+s["client_id"]},
        {"Effect":"Allow","Action":"iot:Subscribe","Resource":root+":topicfilter/"+s["topic"]},
        {"Effect":"Allow","Action":"iot:Receive","Resource":root+":topic/"+s["topic"]}]}


def prediction(kind,obj):
    require(isinstance(obj,dict) and set(obj)==SCHEMAS[kind],"wrong prediction schema")
    for key,value in obj.items():
        require(finite(value) and 0<=value<=1,"nonfinite or out-of-range prediction")
        if key.endswith(("_pred","is_anomaly")):
            require(value in (0,1),"invalid binary prediction")
    return obj


def check_plan(plan):
    require(isinstance(plan,dict) and plan.get("schema_version")==1
            and plan.get("origin")=="synthetic","invalid plan")
    s=plan.get("scope")
    require(isinstance(s,dict),"missing scope")
    require(s==scope(s.get("account"),s.get("region"),s.get("thing"),s.get("run_id")),
            "scope/topic mismatch")
    kind=plan.get("formulation")
    require(isinstance(kind,str) and kind in SCHEMAS,"unsupported model")
    require(match(plan.get("archive_sha256"),r"[0-9a-f]{64}"),"missing package hash")
    rows=plan.get("expected")
    require(isinstance(rows,list) and 16<=len(rows)<=128,"expected 16–128 oracle rows")
    for row in rows:
        prediction(kind,row)
    return plan


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()


def prepare(model_dir,csv,output,s):
    # Native model loading only for trusted owner-trained artifacts.
    import pandas as pd
    from pdm.base import PDMModel
    from examples.greengrass_preflight.prepare import build
    import yaml

    model_dir,csv,output=map(Path,(model_dir,csv,output))
    require(not output.exists(),"output directory must be new")
    meta=load(model_dir/"metadata.json")
    kind=meta.get("formulation")
    require(isinstance(kind,str) and kind in SCHEMAS,"unsupported model")
    features=meta.get("feature_names")
    require(isinstance(features,list) and bool(features) and len(set(features))==len(features)
            and all(isinstance(x,str) for x in features),"invalid model features")
    rows=pd.read_csv(csv)
    require(16<=len(rows)<=128 and set(features)<=set(rows.columns),"CSV rows/features mismatch")
    require(all(finite(v) for row in rows[features].itertuples(index=False,name=None) for v in row),
            "CSV model features must be finite numeric values")
    model=PDMModel.get_model_class(kind).load(model_dir)
    expected=json.loads(model.predict(rows[features]).predictions.to_json(orient="records",double_precision=15))
    require(len(expected)==len(rows),"oracle length mismatch")
    for row in expected:
        prediction(kind,row)
    output.mkdir(parents=True,exist_ok=False)
    manifest=build(model_dir,csv,output/"package")
    plan=check_plan({"schema_version":1,"origin":"synthetic","scope":s,"formulation":kind,
                     "archive_sha256":manifest["archive_sha256"],"expected":expected})
    write(output/"plan.json",plan)
    write(output/"subscriber-policy-example.json",policy(s))
    # Deliberately not a cloud deployment request; owner must configure the approved device.
    write(output/"component-configuration-example.json",{
        "PredictionTopic":s["topic"],"SensorSource":"csv","InferenceIntervalSeconds":"2",
        "SensorMonitoring":{},"accessControl":{"aws.greengrass.ipc.mqttproxy":{
            "pdm-cloud-qualification:publish:1":{"policyDescription":"Exact disposable topic",
            "operations":["aws.greengrass#PublishToIoTCore"],"resources":[s["topic"]]}}}})
    print("Offline package and oracle prepared; no AWS resources created.")


def validate_endpoint(endpoint,s):
    require(match(endpoint,r"[a-z0-9]+-ats\.iot\."+re.escape(s["region"])+r"\.amazonaws\.com"),
            "explicit AWS IoT ATS endpoint in approved region required")


def collect(connection, qos_one, plan, endpoint, duration, stop, interrupted):
    """Capture exact-topic MQTT receipt evidence; connection supplied by caller.
    No publisher or cloud management APIs. Connection interruption fails the gate.
    """
    check_plan(plan)
    validate_endpoint(endpoint,plan["scope"])
    require(type(duration) is int and 5<=duration<=300,"capture duration 5–300 seconds")
    lock=threading.Lock()
    records=[]
    errors=[]
    started=time.time()
    suback=None
    def receive(topic,payload,dup,qos,retain,**kwargs):
        with lock:
            try:
                require(len(records)<MAX_MESSAGES,"capture message cap exceeded")
                require(len(payload)<=4096,"payload too large")
                records.append({"topic":topic,"payload":payload.decode("utf-8"),
                                "received_at":time.time(),"qos":int(qos),
                                "dup":dup,"retain":retain})
            except (ValueError,UnicodeError,TypeError) as exc:
                errors.append(str(exc))
                stop.set()
    try:
        connection.connect().result(timeout=15)
        future,_=connection.subscribe(topic=plan["scope"]["topic"],qos=qos_one,callback=receive)
        ack=future.result(timeout=15)
        require(ack.get("topic")==plan["scope"]["topic"] and ack.get("qos")==qos_one,
                "exact QoS1 subscription not granted")
        suback=time.time()
        print("SUBACK received. Start the approved disposable component now.",file=sys.stderr,flush=True)
        stop.wait(duration)
    except Exception as exc:
        errors.append("connection/subscription failed: "+type(exc).__name__)
    finally:
        try:
            connection.disconnect().result(timeout=15)
        except Exception as exc:
            errors.append("disconnect failed: "+type(exc).__name__)
    ended=time.time()
    if interrupted.is_set():
        errors.append("connection interrupted")
    with lock:
        return {"schema_version":1,"source":"owner_subscriber_capture","plan_sha256":plan_digest(plan),
                "endpoint":endpoint,"topic":plan["scope"]["topic"],"started_at":started,
                "suback_at":suback,"ended_at":ended,"errors":errors.copy(),"messages":records.copy()}


def capture(plan,endpoint,cert,key,ca,output,duration,authorized):
    require(authorized,"explicit owner authorization required")
    check_plan(plan)
    validate_endpoint(endpoint,plan["scope"])
    require(type(duration) is int and 5<=duration<=300,"capture duration 5–300 seconds")
    require(all(Path(p).is_file() for p in (cert,key,ca)),"certificate/key/CA files required")
    require(not Path(output).exists(),"output must not exist")
    from awscrt import mqtt
    from awsiot import mqtt_connection_builder
    stop,interrupted=threading.Event(),threading.Event()
    def on_interrupted(connection,error,**kwargs):
        interrupted.set()
        stop.set()
    # No automatic resource creation, publish, wildcard subscription or insecure TLS.
    conn=mqtt_connection_builder.mtls_from_path(endpoint=endpoint,port=8883,
        cert_filepath=str(cert),pri_key_filepath=str(key),ca_filepath=str(ca),
        client_id=plan["scope"]["client_id"],clean_session=True,keep_alive_secs=30,
        on_connection_interrupted=on_interrupted)
    with Path(output).open("x",encoding="utf-8") as f:
        result=collect(conn,mqtt.QoS.AT_LEAST_ONCE,plan,endpoint,duration,stop,interrupted)
        json.dump(result,f,indent=2,allow_nan=False)
        f.write("\n")
    require(not result["errors"],"capture failed; inspect recorded errors")


def verify(plan,capture):
    check_plan(plan)
    require(isinstance(capture,dict) and capture.get("schema_version")==1
            and capture.get("source")=="owner_subscriber_capture","invalid capture")
    require(capture.get("plan_sha256")==plan_digest(plan),"wrong plan hash")
    validate_endpoint(capture.get("endpoint"),plan["scope"])
    require(capture.get("topic")==plan["scope"]["topic"] and capture.get("errors")==[],
            "topic mismatch or capture error")
    start,ack,end=(capture.get(x) for x in ("started_at","suback_at","ended_at"))
    require(all(finite(x) for x in (start,ack,end)) and 0<start<=ack<=end
            and end-start<=350,"invalid capture time window")
    messages=capture.get("messages")
    require(isinstance(messages,list) and 0<len(messages)<=MAX_MESSAGES,"invalid receipt count")
    seen={}
    duplicates=0
    last_timestamp=last_receipt=0
    expected=plan["expected"]
    for record in messages:
        require(isinstance(record,dict) and record.get("topic")==plan["scope"]["topic"]
                and type(record.get("qos")) is int and record["qos"]==1
                and record.get("retain") is False and type(record.get("dup")) is bool,
                "unexpected topic, QoS or retained message")
        receipt=record.get("received_at")
        require(finite(receipt) and ack<=receipt<=end and receipt>=last_receipt,
                "invalid or unordered receipt time")
        last_receipt=receipt
        raw=record.get("payload")
        require(isinstance(raw,str) and len(raw.encode("utf-8"))<=4096,"invalid payload")
        p=strict_json(raw)
        require(isinstance(p,dict) and set(p)=={"status","device_id","timestamp","formulation","predictions"}
                and p["status"]=="success" and p["device_id"]==plan["scope"]["thing"]
                and p["formulation"]==plan["formulation"],"unexpected prediction identity/status")
        ts=p["timestamp"]
        require(finite(ts) and ack-5<=ts<=receipt+5,"stale/future prediction timestamp")
        actual=prediction(plan["formulation"],p["predictions"])
        canonical=json.dumps(p,sort_keys=True,separators=(",",":"),allow_nan=False)
        if ts in seen:
            require(seen[ts]==canonical,"conflicting payload at same timestamp")
            duplicates+=1
            continue
        require(ts>last_timestamp,"unique predictions out of order")
        reference=expected[len(seen)%len(expected)]
        require(all(math.isclose(actual[k],v,rel_tol=1e-6,abs_tol=1e-8) for k,v in reference.items()),
                f"prediction parity mismatch at unique sample {len(seen)}")
        seen[ts]=canonical
        last_timestamp=ts
    require(len(seen)>=len(expected),"incomplete first replay cycle")
    return {"schema_version":1,"status":"EVIDENCE_CONSISTENCY_PASS","plan_sha256":plan_digest(plan),
            "formulation":plan["formulation"],"unique_predictions":len(seen),
            "exact_payload_duplicates":duplicates,"complete_cycles":len(seen)//len(expected),
            "extra_cycle_samples":len(seen)%len(expected),
            "subscriber_qos":1,"cloud_authenticity_independently_verified":False,
            "publisher_puback_verified":False,"cleanup_verified":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("prepare")
    for name in ("account","region","thing","run-id"):
        p.add_argument("--"+name,required=True)
    for name in ("model-dir","csv","output"):
        p.add_argument("--"+name,type=Path,required=True)
    c=sub.add_parser("capture")
    for name in ("plan","cert","key","ca","output"):
        c.add_argument("--"+name,type=Path,required=True)
    c.add_argument("--endpoint",required=True)
    c.add_argument("--duration",type=int,default=120)
    c.add_argument("--authorize-existing-test",action="store_true")
    v=sub.add_parser("verify")
    for name in ("plan","capture","output"):
        v.add_argument("--"+name,type=Path,required=True)
    a=parser.parse_args()
    try:
        if a.command=="prepare":
            prepare(a.model_dir,a.csv,a.output,scope(a.account,a.region,a.thing,a.run_id))
        elif a.command=="capture":
            capture(load(a.plan),a.endpoint,a.cert,a.key,a.ca,a.output,a.duration,a.authorize_existing_test)
        else:
            result=verify(load(a.plan),load(a.capture))
            write(a.output,result)
            print(json.dumps(result,indent=2))
    except (ValueError,TypeError,KeyError,OSError) as exc:
        parser.error(str(exc))


if __name__=="__main__":
    main()
