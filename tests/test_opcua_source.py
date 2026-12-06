from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "edge_component"), *sys.path]):
    from sensor_sources.opcua_source import OpcuaSource, decode_values


def dv(value, good=True):
    return SimpleNamespace(StatusCode=SimpleNamespace(is_good=lambda: good),
                           Value=SimpleNamespace(Value=value))


def test_decode_numeric():
    assert decode_values([dv(24), dv(-2.5)], ["voltage", "temp"]) == {"voltage":24,"temp":-2.5}


@pytest.mark.parametrize("value", [True, None, "24", [1], float("nan"), float("inf")])
def test_invalid_scalar(value):
    with pytest.raises(ValueError):
        decode_values([dv(value)], ["a"])


def test_bad_quality_and_count():
    with pytest.raises(ValueError, match="not Good"):
        decode_values([dv(24, False)], ["a"])
    with pytest.raises(ValueError, match="count"):
        decode_values([], ["a"])


@pytest.mark.parametrize("nodes", [
    {}, {"a":"i=1"}, {"a":"ns=0;i=1"}, {"a":"ns=2;i=-1"},
    {"a":"ns=2;i=4294967296"}, {"a":"ns=2;s="}, {"":"ns=2;i=1"},
    {"a":"ns=2;i=1","b":"ns=2;i=1"}, {"a":2},
])
def test_bad_node_map(nodes):
    with pytest.raises(ValueError):
        OpcuaSource(nodes)


@pytest.mark.parametrize("kwargs", [
    {"endpoint":"opc.tcp://example.com:4840/pdm/"},
    {"endpoint":"opc.tcp://127.0.0.1:65536"},
    {"endpoint":"opc.tcp://user@127.0.0.1:4840"},
    {"endpoint":"opc.tcp://127.0.0.1:4840/?x=1"},
    {"interval":0}, {"io_timeout":float("nan")},
])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        OpcuaSource({"a":"ns=2;i=1"}, **kwargs)


def client_fixture():
    client = Mock()
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.read_attributes = AsyncMock(return_value=[dv(24)])
    client.get_node.return_value = "mapped-node"
    return client


def test_worker_read_only_and_cleanup():
    source = OpcuaSource({"a":"ns=2;i=1"}, interval=0.05, io_timeout=0.2)
    client = client_fixture()
    with patch.object(source, "_new_client", return_value=client):
        source.start()
        try:
            assert source.read(1) == {"a":24}
            assert source.continuity_token is not None
            client.get_node.assert_called_with("ns=2;i=1")
            client.read_attributes.assert_awaited_with(["mapped-node"])
        finally:
            source.stop()
        source.stop()
    client.disconnect.assert_awaited()
    assert source.read(0) is None
    assert {call[0] for call in client.method_calls} <= {"connect","disconnect","get_node","read_attributes"}


def test_initial_failure():
    source = OpcuaSource({"a":"ns=2;i=1"}, io_timeout=0.2)
    client = client_fixture()
    client.connect.side_effect = OSError("offline")
    with patch.object(source, "_new_client", return_value=client):
        with pytest.raises(RuntimeError, match="startup failed"):
            source.start()
    client.disconnect.assert_awaited()
    assert source.read(0) is None
