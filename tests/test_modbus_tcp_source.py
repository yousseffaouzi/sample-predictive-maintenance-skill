from pathlib import Path
import sys
from unittest.mock import patch, Mock
import time

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "edge_component"), *sys.path]):
    from sensor_sources.modbus_tcp import Register, ModbusTcpSource, decode_registers


def test_decoding():
    fields = [Register("voltage", 0, scale=0.01), Register("temperature", 1, True, 0.1, 1)]
    assert decode_registers([2400, 65526], fields, 2) == {"voltage":24, "temperature":0}


@pytest.mark.parametrize("words", [[1], [1, True], [1, -1], [1, 65536], [1, 1.5]])
def test_invalid_response(words):
    with pytest.raises(ValueError):
        decode_registers(words, [Register("a", 0)], 2)


@pytest.mark.parametrize("kwargs", [
    {"host":"192.0.2.1"}, {"count":0}, {"count":126}, {"address":65535,"count":2},
    {"device_id":0}, {"port":0}, {"interval":0}, {"io_timeout":float("nan")},
])
def test_invalid_source(kwargs):
    with pytest.raises(ValueError):
        ModbusTcpSource([Register("a",0)], **kwargs)


@pytest.mark.parametrize("kwargs", [
    {"name":""}, {"offset":True}, {"offset":125}, {"scale":0},
    {"scale":float("inf")}, {"signed":1},
])
def test_invalid_register(kwargs):
    with pytest.raises(ValueError):
        Register(**({"name":"a", "offset":0} | kwargs))


def test_duplicate_mapping():
    with pytest.raises(ValueError):
        ModbusTcpSource([Register("a",0),Register("b",0)], count=2)


def test_worker_read_only_and_shutdown():
    source = ModbusTcpSource([Register("a",0)], interval=0.05, io_timeout=0.1)
    client = Mock()
    client.connect.return_value = True
    client.connected = True
    reply = Mock()
    reply.isError.return_value = False
    reply.registers = [12]
    client.read_input_registers.return_value = reply
    with patch.object(source, "_new_client", return_value=client):
        source.start()
        try:
            assert source.read(1) == {"a":12}
            client.read_input_registers.assert_called_with(0, count=1, device_id=1)
            assert source.continuity_token is not None
        finally:
            source.stop()
        source.stop()
    assert source.read(0) is None
    assert client.close.called
    assert {c[0] for c in client.method_calls} <= {"connect","read_input_registers","close"}


def test_initial_connection_failure():
    source = ModbusTcpSource([Register("a",0)], io_timeout=0.1)
    client = Mock()
    client.connect.return_value = False
    with patch.object(source, "_new_client", return_value=client):
        with pytest.raises(RuntimeError, match="startup failed"):
            source.start()
    assert source.read(0) is None
    assert client.close.called
