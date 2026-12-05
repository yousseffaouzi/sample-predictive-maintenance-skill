"""Offline MQTT callback and acquisition contract tests; no broker needed."""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "edge_component"), *sys.path]):
    from sensor_sources.mqtt_source import MqttSensorSource, parse_reading


OK = SimpleNamespace(is_failure=False)
FAIL = SimpleNamespace(is_failure=True)


def message(payload=b'{"adc_code":100}', topic="lab/device1", retain=False):
    return SimpleNamespace(payload=payload, topic=topic, retain=retain)


@pytest.fixture
def source():
    s = MqttSensorSource("lab/device1")
    client = Mock()
    client.subscribe.return_value = (0, 17)
    client.loop_start.return_value = 0

    def connect():
        s._on_connect(client, None, None, OK, None)
        s._on_subscribe(client, None, 17, [OK], None)
        return 0

    client.loop_start.side_effect = connect
    with patch.object(s, "_new_client", return_value=client):
        s.start()
    yield s, client
    s.stop()


@pytest.mark.parametrize("raw", [
    b'{}', b'[]', b'{"a":true}', b'{"a":null}', b'{"a":"1"}',
    b'{"a":NaN}', b'{"a":1e309}', b'{"a":1,"a":2}', b'{" ":1}',
    b'\xff', b'{' + b' ' * 65536,
])
def test_invalid_payload(raw):
    with pytest.raises(ValueError):
        parse_reading(raw)


def test_numeric_features():
    assert parse_reading(b'{"a":0,"b":-2.5}') == {"a":0,"b":-2.5}


@pytest.mark.parametrize("kwargs", [
    {"topic":"#"}, {"topic":"lab/+"}, {"topic":""},
    {"host":"example.com"}, {"port":0}, {"max_age_seconds":0},
])
def test_configuration(kwargs):
    with pytest.raises(ValueError):
        MqttSensorSource(**({"topic":"lab/device1"} | kwargs))


def test_subscription_and_read(source):
    s, client = source
    client.subscribe.assert_called_once_with("lab/device1", qos=0)
    s._on_message(client, None, message())
    assert s.read(0) == {"adc_code":100}
    assert s.read(0) is None


def test_retained_and_wrong_topic_ignored(source):
    s, client = source
    s._on_message(client, None, message(retain=True))
    s._on_message(client, None, message(topic="lab/device2"))
    assert s.read(0) is None


def test_overwrite_resets_continuity(source):
    s, client = source
    s._on_message(client, None, message())
    assert s.read(0) == {"adc_code":100}
    token = s.continuity_token
    s._on_message(client, None, message())
    s._on_message(client, None, message(b'{"adc_code":200}'))
    assert s.read(0) == {"adc_code":200}
    assert s.continuity_token != token


def test_invalid_payload_clears_pending(source):
    s, client = source
    s._on_message(client, None, message())
    s.read(0)
    token = s.continuity_token
    s._on_message(client, None, message())
    s._on_message(client, None, message(b'bad'))
    assert s.read(0) is None
    s._on_message(client, None, message())
    s.read(0)
    assert s.continuity_token != token


def test_disconnect_resubscribe(source):
    s, client = source
    s._on_message(client, None, message())
    s.read(0)
    token = s.continuity_token
    s._on_message(client, None, message())
    s._on_disconnect(client, None, None, FAIL, None)
    assert s.read(0) is None
    s._on_connect(client, None, None, OK, None)
    s._on_message(client, None, message())
    assert s.read(0) is None
    s._on_subscribe(client, None, 17, [OK], None)
    s._on_message(client, None, message())
    assert s.read(0) == {"adc_code":100}
    assert s.continuity_token != token
    assert client.subscribe.call_count == 2


def test_stale_sample_rejected(source):
    s, client = source
    with patch("sensor_sources.mqtt_source.time.monotonic", return_value=100):
        s._on_message(client, None, message())
    with patch("sensor_sources.mqtt_source.time.monotonic", return_value=111):
        assert s.read(0) is None


def test_start_failure_cleans_up():
    s = MqttSensorSource("lab/device1", startup_timeout=0.01)
    client = Mock()
    client.loop_start.return_value = 0
    with patch.object(s, "_new_client", return_value=client):
        with pytest.raises(RuntimeError, match="timed out"):
            s.start()
    client.disconnect.assert_called_once()
    client.loop_stop.assert_called_once()
    assert s.read(0) is None
    s.stop()
    client.disconnect.assert_called_once()
