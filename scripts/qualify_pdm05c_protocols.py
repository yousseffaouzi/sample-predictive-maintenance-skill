"""PDM-05C: matched synthetic diagnostic comparisons over real local protocols.

All measurements are quantized to the same representable Modbus register grid.
Fixtures advance on requests and consumer acknowledgement; not a throughput test.
"""
import asyncio
from contextlib import contextmanager
import json
import socket
import socketserver
import struct
import sys
import threading
import time

from qualify_pdm04c_mqtt import (
    ROOT, SEEDS, SAMPLES, ONSET, LENGTH, config, flags, broker, evaluate,
    generate_readings, EdgeSensorMonitor, EdgeInferenceComponent,
    DeterministicStubModel, prediction,
)
from sensor_sources.modbus_tcp import ModbusTcpSource, Register
from sensor_sources.opcua_source import OpcuaSource
from asyncua import Server, ua
from asyncua.common.callback import CallbackType

SCALES = {
    "supply_voltage_v": .01, "motor_current_a": .01, "electrical_power_w": .01,
    "motor_temperature_c": .01, "rot_speed_rpm": .1, "adc_code": 1,
    "transmitter_current_ma": .01,
}
COMMON = ("stuck_at", "lower_rail", "upper_rail", "loop_low_alarm",
          "loop_high_alarm", "power_inconsistency")
MQTT_ONLY = ("missing_channel", "intermittent_dropout", "sustained_dropout")
NAMES = COMMON + MQTT_ONLY


def quantize(rows):
    result = []
    for row in rows:
        converted = {}
        for key, value in row.items():
            scale = SCALES[key]
            word = round(value / scale)
            if not 0 <= word <= 65535:
                raise AssertionError("fixture exceeds register range")
            converted[key] = word * scale
        result.append(converted)
    return result


class Feed:
    """Exactly one fixture sample per acknowledged poll; no fabricated repeats."""
    def __init__(self, rows):
        self.rows = rows
        self.position = 0
        self.condition = threading.Condition()
        self.permitted = True
        self.closed = False
        self.errors = []

    def take(self):
        with self.condition:
            if not self.condition.wait_for(lambda: self.closed or
                (self.permitted and self.position < len(self.rows)), timeout=15):
                self.errors.append("fixture poll wait timed out")
                return None
            if self.closed:
                return None
            row = self.rows[self.position]
            self.position += 1
            self.permitted = False
            return row

    def acknowledge(self):
        with self.condition:
            self.permitted = True
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()

    def verify(self):
        with self.condition:
            if self.errors or self.position != len(self.rows):
                raise AssertionError(f"fixture sample integrity: {self.position}, {self.errors}")


def exact(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            return None
        data.extend(part)
    return bytes(data)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        feed = self.server.feed
        self.request.settimeout(20)
        try:
            while True:
                header = exact(self.request, 7)
                if header is None:
                    return
                transaction, protocol, length, device = struct.unpack(">HHHB", header)
                if (protocol, length, device) != (0, 6, 7):
                    feed.errors.append("unexpected MBAP header")
                    return
                pdu = exact(self.request, length - 1)
                if pdu is None:
                    return
                if struct.unpack(">BHH", pdu) != (4, 10, len(SCALES)):
                    feed.errors.append("unexpected Modbus function/address/count")
                    return
                row = feed.take()
                if row is None:
                    return
                words = [round(row[key] / scale) for key, scale in SCALES.items()]
                reply = struct.pack(">BB" + "H" * len(words), 4, 2 * len(words), *words)
                self.request.sendall(struct.pack(">HHHB", transaction, 0, len(reply)+1, device) + reply)
        except OSError:
            return


class Fixture(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def collect(source, feed, rows, seed):
    monitor = EdgeSensorMonitor(config(seed))
    direct = EdgeSensorMonitor(config(seed))
    component = EdgeInferenceComponent(ROOT, source, interval=1, local_mode=True)
    component.model = DeterministicStubModel()
    component.formulation = "qualification_stub"
    component.feature_names = list(SCALES)
    first = dict.fromkeys(NAMES)
    last = dict.fromkeys(NAMES, False)
    token = previous = None
    reports = 0
    source.start()
    try:
        for i, expected in enumerate(rows):
            actual = source.read(5)
            now = time.monotonic()
            if actual != expected:
                raise AssertionError(f"sample {i} mismatch: {actual!r} != {expected!r}")
            current = source.continuity_token
            if i and current != token:
                raise AssertionError("unexpected continuity reset")
            if previous is not None and not 0 < now-previous <= monitor.max_gap_seconds:
                raise AssertionError("unexpected receipt gap")
            token, previous = current, now
            report = monitor.observe(actual, now)
            if report != direct.observe(expected, now):
                raise AssertionError("direct diagnostic parity failed")
            if prediction(component, actual) != prediction(component, expected):
                raise AssertionError("stub prediction parity failed")
            if report is not None:
                json.dumps(report, allow_nan=False)
                reports += 1
                last = flags(report)
                for name, active in last.items():
                    if active and first[name] is None:
                        first[name] = i
            feed.acknowledge()
        feed.verify()
        if reports != len(rows)-4:
            raise AssertionError("report cadence mismatch")
        return {"sent":len(rows), "received":len(rows), "reports":reports,
                "prediction_parity_samples":len(rows),
                "first_alert_positions":first, "last_alert_flags":last}
    finally:
        feed.close()
        source.stop()


def modbus(rows, seed):
    feed = Feed(rows)
    with Fixture(("127.0.0.1", 0), Handler) as server:
        server.feed = feed
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        source = ModbusTcpSource(
            [Register(name, i, scale=scale) for i,(name,scale) in enumerate(SCALES.items())],
            address=10, count=len(SCALES), device_id=7, port=server.server_address[1],
            interval=.01, io_timeout=5,
        )
        try:
            return collect(source, feed, rows, seed)
        finally:
            feed.close()
            server.shutdown()
            thread.join(timeout=3)


async def opcua_async(rows, seed):
    feed = Feed(rows)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"opc.tcp://127.0.0.1:{port}/pdm/"
    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    server.set_identity_tokens([ua.AnonymousIdentityToken])
    ns = await server.register_namespace("urn:pdm:disposable:benchmark")
    motor = await server.nodes.objects.add_object(ua.NodeId("Motor",ns),"Motor")
    nodes = {}
    for key in SCALES:
        nodes[key] = await motor.add_variable(ua.NodeId(key, ns), key, float(rows[0][key]))
    ids = {node.nodeid for node in nodes.values()}

    async def before_read(event, service):
        if not event.is_external:
            return
        requested = [item.NodeId for item in event.request_params.NodesToRead
                     if item.AttributeId == ua.AttributeIds.Value]
        if not ids.intersection(requested):
            return  # session/keepalive reads are not sensor polls
        if set(requested) != ids or len(requested) != len(ids):
            feed.errors.append("unexpected partial or duplicate OPC UA node read")
            return
        row = await asyncio.to_thread(feed.take)
        if row is None:
            return
        for key, node in nodes.items():
            await server.write_attribute_value(
                node.nodeid, ua.DataValue(ua.Variant(float(row[key]),ua.VariantType.Double)))

    def before_write(event, service):
        if event.is_external:
            feed.errors.append("unexpected external OPC UA write")
            raise RuntimeError("fixture is read-only for external clients")

    server.subscribe_server_callback(CallbackType.PreRead, before_read)
    server.subscribe_server_callback(CallbackType.PreWrite, before_write)
    await server.start()
    source = OpcuaSource({key:f"ns={ns};s={key}" for key in nodes},
                         endpoint=endpoint, interval=.01, io_timeout=5)
    try:
        result = await asyncio.to_thread(collect, source, feed, rows, seed)
        if feed.errors:
            raise AssertionError(str(feed.errors))
        return result
    finally:
        feed.close()
        await asyncio.to_thread(source.stop)
        await server.stop()


def opcua(rows, seed):
    return asyncio.run(opcua_async(rows, seed))


def run():
    cases = []
    with broker() as port:
        for seed in SEEDS:
            for name in NAMES:
                normal = quantize(generate_readings(seed,SAMPLES))
                faulty = quantize(generate_readings(seed,SAMPLES,name,ONSET,LENGTH))
                reference = None
                for protocol, reader in (
                    ("mqtt", lambda rows, seed: evaluate(rows,seed,port)),
                    ("modbus",modbus), ("opcua",opcua),
                ):
                    if protocol != "mqtt" and name in MQTT_ONLY:
                        continue
                    control, fault = reader(normal,seed), reader(faulty,seed)
                    if reference is None:
                        reference = (control,fault)
                    elif (control,fault) != reference:
                        raise AssertionError(f"protocol parity failed {seed}/{name}/{protocol}")
                    first = fault["first_alert_positions"][name]
                    schema = name == "missing_channel"
                    premature = not schema and first is not None and first < ONSET
                    detected = first is not None and not premature
                    control_alert = any(v is not None for v in control["first_alert_positions"].values())
                    recovered = None if schema else not fault["last_alert_flags"][name]
                    case = {"protocol":protocol,"seed":seed,"scenario":name,
                            "detected":detected,"control_alert":control_alert,"premature":premature,
                            "latency_samples":first-ONSET if detected and not schema else None,
                            "recovered":recovered,"control":control,"fault":fault}
                    cases.append(case)
                    print(f"{protocol} seed={seed} scenario={name} detected={detected} first={first} recovered={recovered}",
                          file=sys.stderr,flush=True)
    runs = [c[k] for c in cases for k in ("control","fault")]
    summary = {"cases":len(cases),"detected":sum(c["detected"] for c in cases),
               "control_alerts":sum(c["control_alert"] for c in cases),
               "premature":sum(c["premature"] for c in cases),
               "recovered_temporal":sum(c["recovered"] is True for c in cases),
               "sent":sum(r["sent"] for r in runs),"received":sum(r["received"] for r in runs),
               "stub_prediction_parity":sum(r["prediction_parity_samples"] for r in runs),
               "common_protocol_pairs":sum(c["protocol"]!="mqtt" for c in cases)}
    return {"schema_version":1,"origin":"synthetic","pacing":"fixture_consumer_acknowledged",
            "quantization_scales":SCALES,"excluded_for_modbus_and_opcua":list(MQTT_ONLY),
            "summary":summary,"cases":cases}


if __name__ == "__main__":
    report = run()
    print(json.dumps(report,indent=2,allow_nan=False),flush=True)
    s = report["summary"]
    if not (s["cases"] == s["detected"] == 63 and
            s["control_alerts"] == s["premature"] == 0 and
            s["recovered_temporal"] == 60 and
            s["sent"] == s["received"] == s["stub_prediction_parity"] == 5040 and
            s["common_protocol_pairs"] == 36):
        raise SystemExit("PDM-05C acceptance gate failed")
