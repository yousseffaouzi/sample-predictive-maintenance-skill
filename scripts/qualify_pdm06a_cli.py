"""Requalify real local protocol transport through unified JSON CLI factory."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import qualify_pdm04c_mqtt as mqtt
import qualify_pdm05c_protocols as multi
from main import _build_source


def configured(protocol, config, interval):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "source.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        args = SimpleNamespace(local=True, source_config=path, interval=interval, csv_path=None)
        return _build_source(protocol, args, multi.ROOT)


def mqtt_factory(topic, **kwargs):
    return configured("mqtt", {"topic":topic, **kwargs}, 1.0)


def modbus_factory(registers, *, interval, **kwargs):
    from dataclasses import asdict
    return configured("modbus", {"registers":[asdict(r) for r in registers], **kwargs}, interval)


def opcua_factory(nodes, *, interval, **kwargs):
    return configured("opcua", {"nodes":nodes, **kwargs}, interval)


def run():
    mqtt.MqttSensorSource = mqtt_factory
    multi.ModbusTcpSource = modbus_factory
    multi.OpcuaSource = opcua_factory
    report = multi.run()
    report["source_selection"] = "unified JSON CLI factory"
    print(json.dumps(report, indent=2, allow_nan=False), flush=True)
    s = report["summary"]
    if not (s["cases"] == s["detected"] == 63 and
            s["control_alerts"] == s["premature"] == 0 and
            s["recovered_temporal"] == 60 and
            s["sent"] == s["received"] == s["stub_prediction_parity"] == 5040 and
            s["common_protocol_pairs"] == 36):
        raise SystemExit("unified CLI requalification failed")


if __name__ == "__main__":
    run()
