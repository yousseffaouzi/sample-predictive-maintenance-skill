"""Unified local source CLI contract; no optional client libraries needed."""
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "edge_component"), *sys.path]):
    from main import _build_source
    from sensor_sources.config import load_source_config, build_local_source


def args(**kwargs):
    return SimpleNamespace(**({"local":True,"csv_path":None,"interval":1.0} | kwargs))


CONFIGS = {
    "mqtt":{"topic":"lab/device1"},
    "modbus":{"count":2,"registers":[{"name":"voltage","offset":0,"scale":.01}]},
    "opcua":{"nodes":{"voltage":"ns=2;s=Voltage"}},
}


@pytest.mark.parametrize("protocol", CONFIGS)
def test_config_source(protocol, tmp_path):
    path = tmp_path / "source.json"
    path.write_text(json.dumps(CONFIGS[protocol]))
    source = _build_source(protocol, args(source_config=path), tmp_path)
    assert source.name == {"mqtt":"mqtt","modbus":"modbus-tcp","opcua":"opcua"}[protocol]


@pytest.mark.parametrize("protocol", CONFIGS)
def test_live_requires_local(protocol, tmp_path):
    with pytest.raises(ValueError, match="--local"):
        _build_source(protocol,args(local=False),tmp_path)


@pytest.mark.parametrize("protocol", CONFIGS)
def test_missing_and_wrong_config(protocol,tmp_path):
    with pytest.raises(ValueError,match="configuration required"):
        _build_source(protocol,args(),tmp_path)
    with pytest.raises(ValueError,match="unknown"):
        build_local_source(protocol,CONFIGS[protocol] | {"unexpected":1},1)
    with pytest.raises(ValueError,match="interval"):
        build_local_source(protocol,CONFIGS[protocol],float("nan"))


def test_csv_default_and_explicit_path(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "device_sensors.csv"
    path.write_text("a\n1\n")
    for a in (args(),args(csv_path=path,local=False)):
        source = _build_source("csv",a,tmp_path)
        assert source.csv_path == path
        assert source.name == "csv-replay"


def test_legacy_mqtt_flags(tmp_path):
    source = _build_source("mqtt",args(mqtt_topic="lab/a",mqtt_port=1884,mqtt_max_age=2),tmp_path)
    assert (source.topic,source.port,source.max_age_seconds) == ("lab/a",1884,2)


@pytest.mark.parametrize("protocol", ["modbus","opcua"])
def test_legacy_config_alias(protocol,tmp_path):
    p = tmp_path / "source.json"
    p.write_text(json.dumps(CONFIGS[protocol]))
    source = _build_source(protocol,args(**{protocol+"_config":p}),tmp_path)
    assert source.name.startswith(protocol)


@pytest.mark.parametrize("protocol,kwargs",[
    ("mqtt",{"source_config":"a","mqtt_topic":"b"}),
    ("modbus",{"source_config":"a","modbus_config":"b"}),
    ("opcua",{"modbus_config":"b"}),
    ("csv",{"source_config":"a"}),
    ("csv",{"mqtt_topic":"b"}),
    ("mqtt",{"mqtt_topic":"b","csv_path":"c"}),
])
def test_conflicting_flags(protocol,kwargs,tmp_path):
    with pytest.raises(ValueError):
        _build_source(protocol,args(**kwargs),tmp_path)


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"a":{"b":1,"b":2}}', '{"a":NaN}', '[]', '{'])
def test_strict_json(raw,tmp_path):
    p = tmp_path / "source.json"
    p.write_text(raw)
    with pytest.raises(ValueError):
        load_source_config(p)


@pytest.mark.parametrize("protocol,config",[
    ("mqtt",{"topic":"lab/#"}),
    ("mqtt",{"topic":"lab/a","host":"192.0.2.1"}),
    ("modbus",{"registers":[]}),
    ("modbus",{"registers":[{"name":"v","offset":0,"unexpected":1}]}),
    ("modbus",{"registers":[{"name":"v","offset":0}],"host":"192.0.2.1"}),
    ("opcua",{"nodes":{"v":"ns=2;i=1"},"endpoint":"opc.tcp://192.0.2.1:4840"}),
])
def test_safety_guards(protocol,config):
    with pytest.raises(ValueError):
        build_local_source(protocol,config,1)


def test_cli_help_without_optional_clients():
    p = subprocess.run([sys.executable,str(ROOT/"edge_component/main.py"),"--help"],
                       capture_output=True,text=True,timeout=30)
    assert p.returncode == 0, p.stderr
    assert "--source-config" in p.stdout


def test_cli_invalid_config_precedes_model_load(tmp_path):
    p = subprocess.run([sys.executable,str(ROOT/"edge_component/main.py"),
                        "--local","--source","mqtt","--source-config",str(tmp_path/"missing.json")],
                       capture_output=True,text=True,timeout=30)
    assert p.returncode == 2
    assert "missing.json" in p.stderr
    assert "Traceback" not in p.stderr
