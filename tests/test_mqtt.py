import json
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from lightsentinel.config import PayloadFormat, load_config
from lightsentinel.detector import (
    DetectorEvent,
    EventKind,
    EventState,
    FrameMetrics,
    GlareThresholds,
)
from lightsentinel.mqtt_publisher import (
    _availability_topic,
    _build_event_payload,
    _build_ha_discovery,
    _iso_timestamp,
)


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.thresholds = GlareThresholds(
            pixel_luma=235, rise=0.005, cooldown_seconds=60.0
        )
        self.event_on = DetectorEvent(
            kind=EventKind.GLARE_DETECTED,
            state=EventState.ON,
            metrics=FrameMetrics(blob_ratio=0.45678),
        )
        self.timestamp = datetime(2026, 1, 15, 1, 2, 3, 456000, tzinfo=timezone.utc)

    def test_json_payload(self):
        payload = _build_event_payload(
            self.event_on,
            camera_name="Camera 01",
            payload_format=PayloadFormat.JSON,
            thresholds=self.thresholds,
            timestamp=self.timestamp,
        )
        data = json.loads(payload)
        self.assertEqual(data["camera"], "Camera 01")
        self.assertEqual(data["event"], "glare_detected")
        self.assertEqual(data["state"], "ON")
        self.assertEqual(data["timestamp"], "2026-01-15T01:02:03.456Z")
        self.assertEqual(data["metrics"]["blob_ratio"], 0.4568)
        self.assertEqual(data["thresholds"]["cooldown_seconds"], 60.0)
        self.assertEqual(data["thresholds"]["rise"], 0.005)
        self.assertEqual(data["thresholds"]["pixel_luma"], 235)
        self.assertNotIn("min_blob", data["thresholds"])

    def test_text_payload(self):
        on = _build_event_payload(
            self.event_on,
            camera_name="Camera 01",
            payload_format=PayloadFormat.TEXT,
            thresholds=self.thresholds,
            timestamp=self.timestamp,
        )
        self.assertEqual(on, "ON")

        event_off = DetectorEvent(
            kind=EventKind.GLARE_CLEARED,
            state=EventState.OFF,
            metrics=FrameMetrics(blob_ratio=0.0),
        )
        off = _build_event_payload(
            event_off,
            camera_name="Camera 01",
            payload_format=PayloadFormat.TEXT,
            thresholds=self.thresholds,
            timestamp=self.timestamp,
        )
        self.assertEqual(off, "OFF")

    def test_iso_timestamp_utc(self):
        local = datetime(2026, 1, 15, 2, 0, tzinfo=ZoneInfo("Europe/Rome"))
        self.assertEqual(_iso_timestamp(local), "2026-01-15T01:00:00.000Z")


class DiscoveryTests(unittest.TestCase):
    def _cfg(self, **overrides):
        env = {"LS_RTSP_URL": "rtsp://user:pass@camera.local/stream"}
        env.update(overrides)
        return load_config(env)

    def test_availability_topic(self):
        self.assertEqual(
            _availability_topic("lightsentinel/glare"),
            "lightsentinel/glare/availability",
        )
        self.assertEqual(
            _availability_topic("home/glare/"), "home/glare/availability"
        )

    def test_json_discovery(self):
        cfg = self._cfg(
            LS_CAMERA_NAME="Camera 01",
            LS_MQTT_TOPIC="home/garden/glare",
            LS_MQTT_PAYLOAD_FORMAT="json",
            LS_HA_DISCOVERY_PREFIX="homeassistant",
        )
        topic, payload = _build_ha_discovery(cfg)
        self.assertEqual(
            topic, "homeassistant/binary_sensor/lightsentinel_camera_01_glare/config"
        )
        data = json.loads(payload)
        self.assertEqual(data["name"], "Glare")
        self.assertTrue(data["has_entity_name"])
        self.assertEqual(data["unique_id"], "lightsentinel_camera_01_glare")
        self.assertEqual(data["state_topic"], "home/garden/glare")
        self.assertEqual(data["availability_topic"], "home/garden/glare/availability")
        self.assertEqual(data["value_template"], "{{ value_json.state }}")
        self.assertEqual(data["payload_on"], "ON")
        self.assertEqual(data["payload_off"], "OFF")
        self.assertEqual(data["device_class"], "tamper")
        self.assertEqual(data["device"]["identifiers"], ["lightsentinel_camera_01"])

    def test_text_discovery(self):
        cfg = self._cfg(LS_MQTT_PAYLOAD_FORMAT="text", LS_CAMERA_NAME="Garden")
        topic, payload = _build_ha_discovery(cfg)
        self.assertIn("lightsentinel_garden_glare", topic)
        data = json.loads(payload)
        self.assertNotIn("value_template", data)
        self.assertEqual(data["payload_on"], "ON")
        self.assertEqual(data["payload_off"], "OFF")

    def test_camera_name_discovery(self):
        cfg = self._cfg(
            LS_CAMERA_NAME="Annke",
            LS_MQTT_TOPIC="lightsentinel/front/glare",
        )
        topic, payload = _build_ha_discovery(cfg)
        self.assertEqual(
            topic, "homeassistant/binary_sensor/lightsentinel_annke_glare/config"
        )
        data = json.loads(payload)
        self.assertEqual(data["unique_id"], "lightsentinel_annke_glare")
        self.assertEqual(data["state_topic"], "lightsentinel/front/glare")
        self.assertEqual(data["device"]["name"], "LightSentinel Annke")
        self.assertEqual(data["device"]["identifiers"], ["lightsentinel_annke"])


if __name__ == "__main__":
    unittest.main()
