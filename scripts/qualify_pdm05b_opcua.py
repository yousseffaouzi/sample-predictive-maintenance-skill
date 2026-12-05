"""Disposable real OPC UA server qualification, no industrial network."""
import asyncio
from pathlib import Path
import socket
import sys
import time

from asyncua import Server, ua
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge_component"))
from sensor_sources.opcua_source import OpcuaSource


async def make_server(endpoint, voltage, temperature):
    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    server.set_identity_tokens([ua.AnonymousIdentityToken])
    ns = await server.register_namespace("urn:pdm:disposable:qualification")
    motor = await server.nodes.objects.add_object(ua.NodeId("Motor", ns), "Motor")
    a = await motor.add_variable(ua.NodeId("Voltage", ns), "Voltage", voltage)
    b = await motor.add_variable(ua.NodeId("Temperature", ns), "Temperature", temperature)
    # No set_writable calls; only the test server's internal session changes values.
    await server.start()
    return server, ns, a, b


async def wait_for(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition timed out")


async def run():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"opc.tcp://127.0.0.1:{port}/pdm/"
    server, ns, a, b = await make_server(endpoint, 24.0, -2.5)
    source = OpcuaSource({"voltage":f"ns={ns};s=Voltage",
                         "temperature":f"ns={ns};s=Temperature"},
                        endpoint=endpoint, interval=0.12, io_timeout=2)

    def epoch():
        with source._condition:
            return source._epoch

    async def next_reading(expected, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reading = await asyncio.to_thread(source.read, 0.5)
            if reading == expected:
                return
            if reading is not None:
                raise AssertionError(f"unexpected reading: {reading}")
        raise AssertionError(f"missing expected reading: {expected}")

    try:
        await asyncio.to_thread(source.start)
        await next_reading({"voltage":24.0,"temperature":-2.5})
        token = source.continuity_token
        print("PASS real OPC UA session, explicit node mapping and numeric values", flush=True)
        for quality, restored in (
            (ua.StatusCodes.BadSensorFailure, 21.0),
            (ua.StatusCodes.Uncertain, 22.0),
        ):
            old = epoch()
            await b.write_value(ua.DataValue(ua.Variant(-2.5, ua.VariantType.Double),
                                            StatusCode_=ua.StatusCode(quality)))
            # A rejected poll clears pending data and advances the epoch.
            await wait_for(lambda: epoch() > old)
            assert await asyncio.to_thread(source.read, 0.4) is None
            await b.write_value(ua.DataValue(ua.Variant(restored, ua.VariantType.Double),
                                            StatusCode_=ua.StatusCode()))
            await next_reading({"voltage":24.0,"temperature":restored})
            assert source.continuity_token != token
            token = source.continuity_token
            print(f"PASS quality {quality:#x} rejected and recovery resets continuity", flush=True)

        await server.stop()
        server = None
        old = epoch()
        await wait_for(lambda: epoch() > old)
        assert await asyncio.to_thread(source.read, 0.5) is None
        server, ns2, a, b = await make_server(endpoint, 25.0, 23.0)
        assert ns2 == ns
        await next_reading({"voltage":25.0,"temperature":23.0}, timeout=15)
        assert source.continuity_token != token
        print("PASS server interruption, reconnect and continuity reset", flush=True)
        await asyncio.to_thread(source.stop)
        await asyncio.to_thread(source.stop)
        assert source.read(0) is None
        print("PASS repeated shutdown", flush=True)
    finally:
        await asyncio.to_thread(source.stop)
        if server is not None:
            await server.stop()


if __name__ == "__main__":
    asyncio.run(run())
