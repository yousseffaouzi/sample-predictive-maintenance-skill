"""Strict local sensor configuration and lazy protocol source selection.

A flat JSON object is interpreted only by the explicitly selected protocol.
Construction does not open connections or import optional client libraries.
"""
import json
import math
from pathlib import Path

from sensor_sources import CsvReplaySource

PROTOCOLS = ("mqtt", "modbus", "opcua")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"nonfinite JSON constant: {value}")


def load_source_config(path):
    config = json.loads(Path(path).read_text(encoding="utf-8"),
                        object_pairs_hook=_pairs, parse_constant=_constant)
    if not isinstance(config, dict):
        raise ValueError("source configuration must be a JSON object")
    return config


def _keys(config, allowed, required=()):
    if not isinstance(config, dict):
        raise ValueError("source configuration must be an object")
    if set(config) - set(allowed):
        raise ValueError("unknown source configuration keys")
    if set(required) - set(config):
        raise ValueError("required source configuration keys missing")


def build_local_source(protocol, config, interval):
    """Validate a protocol configuration before any network access."""
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval must be finite and positive")
    if protocol == "mqtt":
        from sensor_sources.mqtt_source import MqttSensorSource
        _keys(config, ("topic","host","port","startup_timeout","max_age_seconds"), ("topic",))
        return MqttSensorSource(**config)
    if protocol == "modbus":
        from sensor_sources.modbus_tcp import ModbusTcpSource, Register
        _keys(config, ("registers","host","port","address","count","device_id","io_timeout"), ("registers",))
        fields = config["registers"]
        if not isinstance(fields, list) or not fields:
            raise ValueError("registers must be a nonempty array")
        for field in fields:
            _keys(field, ("name","offset","signed","scale","bias"), ("name","offset"))
        options = {k:v for k,v in config.items() if k != "registers"}
        return ModbusTcpSource([Register(**field) for field in fields], interval=interval, **options)
    if protocol == "opcua":
        from sensor_sources.opcua_source import OpcuaSource
        _keys(config, ("nodes","endpoint","io_timeout"), ("nodes",))
        return OpcuaSource(interval=interval, **config)
    raise ValueError(f"unknown local protocol: {protocol}")
