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
            mean_luma=160.0, pixel_luma=235, bright_ratio=0.20
        )
        self.event_on = DetectorEvent(
            kind=EventKind.GLARE_DETECTED,
            state=EventState.ON,
            metrics=FrameMetrics(mean_luma=180.126, bright_ratio=0.45678),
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
        self.assertEqual(data["metrics"]["mean_luma"], 180.13)
        self.assertEqual(data["metrics"]["bright_ratio"], 0.4568)
        self.assertEqual(data["thresholds"]["mean_luma"], 160.0)
        self.assertEqual(data["thresholds"]["bright_ratio"], 0.2)
        self.assertEqual(data["thresholds"]["pixel_luma"], 235)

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
            metrics=FrameMetrics(45.0, 0.0),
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
        topic, payload = _build_ha_discovery(cfg, cfg.cameras[0])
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
        topic, payload = _build_ha_discovery(cfg, cfg.cameras[0])
        self.assertIn("lightsentinel_garden_glare", topic)
        data = json.loads(payload)
        self.assertNotIn("value_template", data)
        self.assertEqual(data["payload_on"], "ON")
        self.assertEqual(data["payload_off"], "OFF")

    def test_named_discovery(self):
        cfg = load_config(
            {
                "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
                "LS_CAMERA_FRONT_NAME": "Front door",
                "LS_CAMERA_BACK_RTSP_URL": "rtsp://back.local/stream",
                "LS_CAMERA_BACK_NAME": "Back yard",
            }
        )
        cameras = {camera.camera_id: camera for camera in cfg.cameras}
        front, back = cameras["FRONT"], cameras["BACK"]
        front_topic, front_payload = _build_ha_discovery(cfg, front)
        back_topic, back_payload = _build_ha_discovery(cfg, back)

        self.assertIn("lightsentinel_front_glare", front_topic)
        self.assertIn("lightsentinel_back_glare", back_topic)
        front_data = json.loads(front_payload)
        self.assertEqual(front_data["name"], "Glare")
        self.assertTrue(front_data["has_entity_name"])
        self.assertEqual(front_data["state_topic"], "lightsentinel/front/glare")
        self.assertEqual(
            front_data["device"]["name"], "LightSentinel Front door"
        )
        back_data = json.loads(back_payload)
        self.assertEqual(back_data["state_topic"], "lightsentinel/back/glare")
        self.assertNotEqual(front_data["unique_id"], back_data["unique_id"])


if __name__ == "__main__":
    unittest.main()
