"""Optional loopback MQTT acquisition for local edge evaluation.

One topic must represent one device. A bounded latest-value mailbox avoids
stale backlogs; overwrites and known session breaks reset monitor continuity.
"""
import json
import logging
import math
import threading
import time

from sensor_sources.base import SensorSource

logger = logging.getLogger(__name__)
MAX_PAYLOAD = 65536


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate feature key")
        result[key] = value
    return result


def parse_reading(payload):
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("MQTT payload too large")
    data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_pairs)
    if not isinstance(data, dict) or not data:
        raise ValueError("expected a nonempty feature object")
    for key, value in data.items():
        if not key.strip() or type(value) not in (int, float):
            raise ValueError("expected named numeric features")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError("nonfinite feature")
    return data


class MqttSensorSource(SensorSource):
    """Local-only Paho MQTT v2 client, exact topic and one device per source."""

    def __init__(self, topic, host="127.0.0.1", port=1883,
                 startup_timeout=10.0, max_age_seconds=10.0):
        if host not in ("127.0.0.1", "::1"):
            raise ValueError("only literal loopback broker addresses are supported")
        if (not isinstance(topic, str) or not topic or
                any(c in topic for c in ("+", "#", "\x00")) or
                len(topic.encode("utf-8")) > 65535 or topic.startswith("$share/")):
            raise ValueError("an exact, nonshared MQTT topic is required")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid MQTT port")
        for value in (startup_timeout, max_age_seconds):
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise ValueError("timeouts must be finite and positive")
        self.topic, self.host, self.port = topic, host, port
        self.startup_timeout, self.max_age_seconds = startup_timeout, max_age_seconds
        self._condition = threading.Condition()
        self._client = None
        self._ready = False
        self._error = None
        self._subscription_mid = None
        self._pending = None
        self._epoch = 0
        self._delivered_token = None

    @property
    def name(self):
        return "mqtt"

    @property
    def continuity_token(self):
        with self._condition:
            return self._delivered_token

    def _new_client(self):
        try:
            import paho.mqtt.client as mqtt
        except ImportError as exc:
            raise RuntimeError("install optional paho-mqtt>=2,<3 for local MQTT") from exc
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311,
                           clean_session=True)

    def _break_locked(self):
        self._pending = None
        self._epoch += 1
        self._condition.notify_all()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        with self._condition:
            if client is not self._client:
                return
            self._ready = False
            self._subscription_mid = None
            self._break_locked()
            if reason_code.is_failure:
                self._error = "MQTT connection rejected"
            else:
                self._error = None
                rc, mid = client.subscribe(self.topic, qos=0)
                if rc != 0:
                    self._error = "MQTT subscription request failed"
                else:
                    self._subscription_mid = mid
            self._condition.notify_all()

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties):
        with self._condition:
            if client is not self._client or mid != self._subscription_mid:
                return
            self._ready = len(reason_codes) == 1 and not reason_codes[0].is_failure
            self._error = None if self._ready else "MQTT subscription rejected"
            self._condition.notify_all()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self._condition:
            if client is self._client:
                self._ready = False
                self._subscription_mid = None
                self._break_locked()

    def _on_message(self, client, userdata, message):
        with self._condition:
            if (client is not self._client or not self._ready or
                    message.topic != self.topic or message.retain):
                return
            try:
                reading = parse_reading(message.payload)
            except (ValueError, UnicodeError, RecursionError):
                self._break_locked()
                logger.warning("Invalid MQTT sensor payload; continuity reset")
                return
            if self._pending is not None:
                self._break_locked()
            self._pending = (reading, time.monotonic(), self._epoch)
            self._condition.notify_all()

    def start(self):
        with self._condition:
            if self._client is not None:
                raise RuntimeError("MQTT source already started")
            client = self._new_client()
            self._client = client
            self._error = None
            self._ready = False
            self._break_locked()
        try:
            client.on_connect = self._on_connect
            client.on_subscribe = self._on_subscribe
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            client.reconnect_delay_set(min_delay=1, max_delay=10)
            client.connect_async(self.host, self.port, keepalive=30)
            if client.loop_start() != 0:
                raise RuntimeError("MQTT network loop failed to start")
            with self._condition:
                self._condition.wait_for(
                    lambda: self._ready or self._error is not None or self._client is None,
                    timeout=self.startup_timeout,
                )
                if not self._ready:
                    raise RuntimeError(self._error or "MQTT subscription startup timed out")
        except BaseException:
            self.stop()
            raise

    def read(self, timeout):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("read timeout must be finite and nonnegative")
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._client is not None:
                if self._ready and self._pending is not None:
                    reading, received, epoch = self._pending
                    self._pending = None
                    if time.monotonic() - received <= self.max_age_seconds:
                        self._delivered_token = epoch
                        return reading
                    self._break_locked()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._break_locked()
                    return None
                self._condition.wait(remaining)
            return None

    def stop(self):
        with self._condition:
            client, self._client = self._client, None
            self._ready = False
            self._subscription_mid = None
            self._break_locked()
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()
