"""No cloud calls: evidence validation and simulated subscriber contract."""
import copy
from concurrent.futures import Future
import json
from pathlib import Path
import sys
import threading
from unittest.mock import patch

import pytest

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]),*sys.path]):
    from examples.greengrass_preflight import cloud_evidence as e


@pytest.fixture
def data():
    s=e.scope("123456789012","us-east-1","pdm-fixture","a123456789abcdef")
    rows=[{"anomaly_score":i/20,"is_anomaly":int(i>=8)} for i in range(16)]
    plan={"schema_version":1,"origin":"synthetic","scope":s,"formulation":"anomaly_detection",
          "archive_sha256":"a"*64,"expected":rows}
    messages=[]
    for i,row in enumerate(rows):
        p={"status":"success","device_id":s["thing"],"timestamp":101+i,
           "formulation":"anomaly_detection","predictions":row}
        messages.append({"topic":s["topic"],"qos":1,"dup":False,"retain":False,
                         "received_at":101.1+i,"payload":json.dumps(p)})
    capture={"schema_version":1,"source":"owner_subscriber_capture","plan_sha256":e.plan_digest(plan),
             "endpoint":"abc123-ats.iot.us-east-1.amazonaws.com","topic":s["topic"],
             "started_at":99,"suback_at":100,"ended_at":120,"errors":[],"messages":messages}
    return plan,capture


def test_receipt_consistency_and_duplicate(data):
    plan,c=data
    duplicate=copy.deepcopy(c["messages"][3])
    duplicate["received_at"]+=.05
    c["messages"].insert(4,duplicate)
    r=e.verify(plan,c)
    assert r["unique_predictions"]==16
    assert r["exact_payload_duplicates"]==1
    assert r["complete_cycles"]==1
    assert r["status"]=="EVIDENCE_CONSISTENCY_PASS"
    assert not r["publisher_puback_verified"] and not r["cloud_authenticity_independently_verified"]


def mutate_payload(c,key,value):
    p=json.loads(c["messages"][0]["payload"])
    p[key]=value
    c["messages"][0]["payload"]=json.dumps(p)


@pytest.mark.parametrize("mutator",[
    lambda p,c:c.update(plan_sha256="b"*64),
    lambda p,c:c.update(errors=["connection interrupted"]),
    lambda p,c:c.update(endpoint="example.com"),
    lambda p,c:c.update(suback_at=None),
    lambda p,c:c["messages"].pop(),
    lambda p,c:c["messages"][0].update(topic="wrong"),
    lambda p,c:c["messages"][0].update(qos=0),
    lambda p,c:c["messages"][0].update(retain=True),
    lambda p,c:c["messages"][0].update(received_at=99),
    lambda p,c:mutate_payload(c,"device_id","wrong"),
    lambda p,c:mutate_payload(c,"status","error"),
    lambda p,c:mutate_payload(c,"timestamp",80),
    lambda p,c:mutate_payload(c,"predictions",{"anomaly_score":.9,"is_anomaly":0}),
    lambda p,c:mutate_payload(c,"predictions",{"anomaly_score":True,"is_anomaly":0}),
    lambda p,c:c["messages"][0].update(payload='{"x":1,"x":2}'),
    lambda p,c:c["messages"][0].update(payload='{"x":NaN}'),
])
def test_reject_bad_capture(data,mutator):
    mutator(*data)
    with pytest.raises(ValueError):
        e.verify(*data)


def test_conflicting_duplicate(data):
    p,c=data
    r=copy.deepcopy(c["messages"][0])
    payload=json.loads(r["payload"])
    payload["predictions"]["anomaly_score"]=.9
    r["payload"]=json.dumps(payload)
    r["received_at"]+=.01
    c["messages"].insert(1,r)
    with pytest.raises(ValueError,match="conflicting"):
        e.verify(p,c)


def test_policy_and_scope(data):
    p,_=data
    s=p["scope"]
    statements=e.policy(s)["Statement"]
    assert {v["Action"] for v in statements}=={"iot:Connect","iot:Subscribe","iot:Receive"}
    assert all("*" not in v["Resource"] for v in statements)
    assert statements[1]["Resource"].endswith(":topicfilter/"+s["topic"])
    with pytest.raises(ValueError):
        e.scope("123456789012","us-east-1","bad/+","a123456789abcdef")


def test_capture_requires_explicit_owner_authorization(data,tmp_path):
    p,c=data
    with pytest.raises(ValueError,match="authorization"):
        e.capture(p,c["endpoint"],tmp_path/"cert",tmp_path/"key",tmp_path/"ca",tmp_path/"out",5,False)
    assert not (tmp_path/"out").exists()


def done(value):
    f=Future()
    f.set_result(value)
    return f


def test_subscriber_contract_without_network(data):
    p,c=data
    calls=[]
    stop=threading.Event()
    interrupted=threading.Event()
    class FakeConnection:
        def connect(self):
            calls.append("connect")
            return done({})
        def subscribe(self,*,topic,qos,callback):
            calls.append(("subscribe",topic,qos))
            return done({"topic":topic,"qos":qos}),1
        def disconnect(self):
            calls.append("disconnect")
            return done({})
    stop.set() # deterministic immediate exit; no actual waiting
    r=e.collect(FakeConnection(),1,p,c["endpoint"],5,stop,interrupted)
    assert calls==["connect",("subscribe",p["scope"]["topic"],1),"disconnect"]
    assert r["errors"]==[] and r["messages"]==[] and r["suback_at"]
    with pytest.raises(ValueError):
        e.verify(p,r)


def test_subscriber_denied_qos(data):
    p,c=data
    class FakeConnection:
        def connect(self):
            return done({})
        def subscribe(self,*,topic,qos,callback):
            return done({"topic":topic,"qos":0}),1
        def disconnect(self):
            return done({})
    r=e.collect(FakeConnection(),1,p,c["endpoint"],5,threading.Event(),threading.Event())
    assert r["errors"] and r["suback_at"] is None


def test_exclusive_output(tmp_path):
    p=tmp_path/"result.json"
    e.write(p,{"x":1})
    with pytest.raises(FileExistsError):
        e.write(p,{"x":2})
    assert e.load(p)=={"x":1}
