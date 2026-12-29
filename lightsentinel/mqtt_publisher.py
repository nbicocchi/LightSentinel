"""MQTT event publisher (paho-mqtt 2.x) and optional Home Assistant discovery."""

from __future__ import annotations

import json
import logging
import re
import ssl
import threading
from datetime import datetime, timezone
from enum import Enum

import paho.mqtt.client as mqtt

from . import __version__
from .config import CameraConfig, Config, DEFAULT_CAMERA_NAME, MqttQos, PayloadFormat
from .detector import DetectorEvent, EventState, GlareThresholds

log = logging.getLogger(__name__)

_ONLINE = "online"
_OFFLINE = "offline"
MQTT_KEEPALIVE_SECONDS = 30
RECONNECT_MIN_DELAY_SECONDS = 1
RECONNECT_MAX_DELAY_SECONDS = 60
OFFLINE_WAIT_SECONDS = 1.0
_HA_VALUE_TEMPLATE = "{{ value_json.state }}"
_HA_ENTITY_NAME = "Glare"
# Alarmo only accepts these binary_sensor classes; "light" is unsupported.
_HA_DEVICE_CLASS = "tamper"


class _Retain(Enum):
    NO = False
    YES = True


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or DEFAULT_CAMERA_NAME


def _iso_timestamp(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _build_event_payload(
    event: DetectorEvent,
    *,
    camera_name: str,
    payload_format: PayloadFormat,
    thresholds: GlareThresholds,
    timestamp: datetime,
) -> str:
    """Payload MQTT: ON/OFF text, or JSON with metrics and thresholds."""
    if payload_format is PayloadFormat.TEXT:
        return event.state.value

    payload = {
        "camera": camera_name,
        "event": event.kind.value,
        "state": event.state.value,
        "timestamp": _iso_timestamp(timestamp),
        "metrics": {
            "blob_ratio": round(event.metrics.blob_ratio, 4),
            "color_ratio": round(event.metrics.color_ratio, 4),
        },
        "thresholds": {
            "blob_ratio": thresholds.blob_ratio,
            "max_color_ratio": thresholds.max_color_ratio,
            "pixel_luma": thresholds.pixel_luma,
        },
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _availability_topic(topic: str) -> str:
    return f"{topic.rstrip('/')}/availability"


def _build_ha_discovery(cfg: Config, camera: CameraConfig) -> tuple[str, str]:
    """Home Assistant binary_sensor discovery topic and payload."""
    slug = _slugify(camera.camera_id)
    unique_id = f"lightsentinel_{slug}_glare"
    config_topic = f"{cfg.ha_discovery_prefix}/binary_sensor/{unique_id}/config"
    payload: dict[str, object] = {
        "name": _HA_ENTITY_NAME,
        "has_entity_name": True,
        "unique_id": unique_id,
        "object_id": unique_id,
        "state_topic": camera.mqtt_topic,
        "availability_topic": _availability_topic(camera.mqtt_topic),
        "payload_available": _ONLINE,
        "payload_not_available": _OFFLINE,
        "device_class": _HA_DEVICE_CLASS,
        "payload_on": EventState.ON.value,
        "payload_off": EventState.OFF.value,
        "device": {
            "identifiers": [f"lightsentinel_{slug}"],
            "name": f"LightSentinel {camera.name}",
            "manufacturer": "LightSentinel",
            "model": "LightSentinel",
            "sw_version": __version__,
        },
    }
    if camera.mqtt_payload_format is PayloadFormat.JSON:
        payload["value_template"] = _HA_VALUE_TEMPLATE
    return config_topic, json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


class MqttPublisher:
    """Per-camera paho wrapper: auto-reconnect, republish last state."""

    def __init__(
        self, cfg: Config, camera: CameraConfig, thresholds: GlareThresholds
    ) -> None:
        self._cfg = cfg
        self._camera = camera
        self._thresholds = thresholds
        self._qos = camera.mqtt_qos
        self._retain = _Retain.YES if camera.mqtt_retain else _Retain.NO
        self._lock = threading.Lock()
        self._connected = False
        self._stopping = False
        self._last_state_message: str | None = None
        self._availability_topic = _availability_topic(camera.mqtt_topic)

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=camera.mqtt_client_id,
            clean_session=True,
        )
        if cfg.mqtt_username is not None:
            self._client.username_pw_set(cfg.mqtt_username, cfg.mqtt_password)
        if cfg.mqtt_tls:
            context = ssl.create_default_context(cafile=cfg.mqtt_ca_cert)
            if cfg.mqtt_tls_insecure:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            self._client.tls_set_context(context)
        if cfg.ha_discovery_enabled:
            self._client.will_set(
                self._availability_topic,
                _OFFLINE,
                qos=int(camera.mqtt_qos),
                retain=_Retain.YES.value,
            )
        self._client.reconnect_delay_set(
            min_delay=RECONNECT_MIN_DELAY_SECONDS,
            max_delay=RECONNECT_MAX_DELAY_SECONDS,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_connect_fail = self._on_connect_fail

    def start(self) -> None:
        log.info(
            "[%s] Connecting MQTT %s:%s (topic %s, qos %s, retain %s)",
            self._camera.name,
            self._cfg.mqtt_host,
            self._cfg.mqtt_port,
            self._camera.mqtt_topic,
            int(self._qos),
            self._camera.mqtt_retain,
        )
        self._client.connect_async(
            self._cfg.mqtt_host, self._cfg.mqtt_port, keepalive=MQTT_KEEPALIVE_SECONDS
        )
        self._client.loop_start()

    def stop(self) -> None:
        self._stopping = True
        try:
            if self._cfg.ha_discovery_enabled and self._connected:
                info = self._client.publish(
                    self._availability_topic,
                    _OFFLINE,
                    qos=int(MqttQos.AT_LEAST_ONCE),
                    retain=_Retain.YES.value,
                )
                try:
                    info.wait_for_publish(timeout=OFFLINE_WAIT_SECONDS)
                except (RuntimeError, ValueError):
                    pass
            self._client.disconnect()
            self._client.loop_stop()
        except Exception as exc:  # pragma: no cover - shutdown safety
            log.debug("[%s] MQTT shutdown error: %s", self._camera.name, exc)

    def _publish_raw(
        self, topic: str, payload: str, *, qos: MqttQos, retain: _Retain
    ) -> bool:
        info = self._client.publish(
            topic, payload, qos=int(qos), retain=retain.value
        )
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            log.warning(
                "[%s] MQTT publish failed on %s (code %s)",
                self._camera.name,
                topic,
                info.rc,
            )
            return False
        return True

    def _on_connect(
        self, _client, _userdata, _flags, reason_code, _properties=None
    ) -> None:
        if getattr(reason_code, "is_failure", False):
            log.warning(
                "[%s] MQTT connection refused: %s", self._camera.name, reason_code
            )
            return

        self._connected = True
        log.info(
            "[%s] Connected to MQTT broker %s:%s",
            self._camera.name,
            self._cfg.mqtt_host,
            self._cfg.mqtt_port,
        )
        if self._cfg.ha_discovery_enabled:
            topic, payload = _build_ha_discovery(self._cfg, self._camera)
            self._publish_raw(
                topic, payload, qos=MqttQos.AT_LEAST_ONCE, retain=_Retain.YES
            )
            self._publish_raw(
                self._availability_topic,
                _ONLINE,
                qos=MqttQos.AT_LEAST_ONCE,
                retain=_Retain.YES,
            )

        with self._lock:
            last_message = self._last_state_message
        if last_message is not None:
            self._publish_raw(
                self._camera.mqtt_topic,
                last_message,
                qos=self._qos,
                retain=self._retain,
            )

    def _on_connect_fail(self, _client, _userdata) -> None:
        log.warning(
            "[%s] Cannot reach MQTT broker %s:%s; will retry",
            self._camera.name,
            self._cfg.mqtt_host,
            self._cfg.mqtt_port,
        )

    def _on_disconnect(
        self, _client, _userdata, _disconnect_flags, reason_code, _properties=None
    ) -> None:
        was_connected = self._connected
        self._connected = False
        if self._stopping:
            log.debug("[%s] Disconnected from MQTT broker", self._camera.name)
        elif was_connected:
            log.warning(
                "[%s] Disconnected from MQTT broker (%s); reconnecting",
                self._camera.name,
                reason_code,
            )

    def publish_event(
        self, event: DetectorEvent, timestamp: datetime | None = None
    ) -> None:
        when = timestamp or datetime.now(timezone.utc)
        payload = _build_event_payload(
            event,
            camera_name=self._camera.name,
            payload_format=self._camera.mqtt_payload_format,
            thresholds=self._thresholds,
            timestamp=when,
        )
        with self._lock:
            self._last_state_message = payload
            connected = self._connected

        if connected:
            self._publish_raw(
                self._camera.mqtt_topic, payload, qos=self._qos, retain=self._retain
            )
            return

        log.warning(
            "[%s] MQTT disconnected: %s event queued until reconnect",
            self._camera.name,
            event.kind.value,
        )
