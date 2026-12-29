import json
import tempfile
import unittest
from pathlib import Path

from lightsentinel.config import (
    ConfigError,
    LogLevel,
    MqttQos,
    PayloadFormat,
    Transport,
    load_config,
)

BASE_RTSP = "rtsp://user:supersecret@camera.local:554/substream"


def make_env(**overrides):
    env = {"LS_RTSP_URL": BASE_RTSP}
    env.update(overrides)
    return env


class ConfigDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(make_env())

    def test_stream_defaults(self):
        self.assertEqual(self.cfg.rtsp_url, BASE_RTSP)
        self.assertEqual(self.cfg.rtsp_transport, Transport.TCP)
        self.assertEqual(self.cfg.sample_fps, 1.0)
        self.assertEqual(self.cfg.frame_width, 160)
        self.assertEqual(self.cfg.frame_height, 90)
        self.assertEqual(self.cfg.warmup_seconds, 8.0)
        self.assertEqual(self.cfg.stall_timeout_seconds, 15.0)
        self.assertEqual(self.cfg.log_level, LogLevel.INFO)
        self.assertEqual(self.cfg.camera_name, "camera")

    def test_night_defaults(self):
        self.assertEqual(self.cfg.timezone, "UTC")
        self.assertEqual(self.cfg.night_start, "20:00")
        self.assertEqual(self.cfg.night_end, "06:00")
        self.assertTrue(self.cfg.night_enabled)

    def test_detection_defaults(self):
        self.assertEqual(self.cfg.glare_pixel_threshold, 180)
        self.assertEqual(self.cfg.glare_rise_threshold, 0.001)
        self.assertEqual(self.cfg.glare_cooldown_seconds, 60.0)

    def test_mqtt_defaults(self):
        self.assertEqual(self.cfg.mqtt_host, "localhost")
        self.assertEqual(self.cfg.mqtt_port, 1883)
        self.assertIsNone(self.cfg.mqtt_username)
        self.assertIsNone(self.cfg.mqtt_password)
        self.assertFalse(self.cfg.mqtt_tls)
        self.assertIsNone(self.cfg.mqtt_ca_cert)
        self.assertFalse(self.cfg.mqtt_tls_insecure)
        self.assertEqual(self.cfg.mqtt_topic, "lightsentinel/glare")
        self.assertEqual(self.cfg.mqtt_qos, MqttQos.AT_LEAST_ONCE)
        self.assertFalse(self.cfg.mqtt_retain)
        self.assertEqual(self.cfg.mqtt_payload_format, PayloadFormat.JSON)
        self.assertTrue(self.cfg.mqtt_client_id.startswith("lightsentinel-camera-"))
        self.assertFalse(self.cfg.ha_discovery_enabled)
        self.assertEqual(self.cfg.ha_discovery_prefix, "homeassistant")


class ConfigOverrideTests(unittest.TestCase):
    def test_all_overrides_parsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ca = Path(tmp) / "ca.pem"
            ca.write_text("dummy")
            cfg = load_config(
                make_env(
                    LS_RTSP_TRANSPORT="UDP",
                    LS_SAMPLE_FPS="0.5",
                    LS_FRAME_WIDTH="320",
                    LS_FRAME_HEIGHT="180",
                    LS_WARMUP_SECONDS="0",
                    LS_RTSP_STALL_TIMEOUT_SECONDS="30",
                    LS_LOG_LEVEL="debug",
                    LS_CAMERA_NAME="Camera 01",
                    LS_TIMEZONE="Europe/Rome",
                    LS_NIGHT_START="21:00",
                    LS_NIGHT_END="5:30",
                    LS_NIGHT_ENABLED="false",
                    LS_GLARE_PIXEL_THRESHOLD="250",
                    LS_GLARE_RISE_THRESHOLD="0.03",
                    LS_GLARE_COOLDOWN_SECONDS="30",
                    LS_MQTT_HOST="broker.local",
                    LS_MQTT_PORT="8883",
                    LS_MQTT_USERNAME="user",
                    LS_MQTT_PASSWORD="password",
                    LS_MQTT_TLS="true",
                    LS_MQTT_CA_CERT=str(ca),
                    LS_MQTT_TLS_INSECURE="on",
                    LS_MQTT_CLIENT_ID="client-test",
                    LS_MQTT_TOPIC="home/garden/glare",
                    LS_MQTT_QOS="2",
                    LS_MQTT_RETAIN="yes",
                    LS_MQTT_PAYLOAD_FORMAT="TEXT",
                    LS_HA_DISCOVERY_ENABLED="1",
                    LS_HA_DISCOVERY_PREFIX="homeassistant/",
                )
            )
        self.assertEqual(cfg.rtsp_transport, Transport.UDP)
        self.assertEqual(cfg.sample_fps, 0.5)
        self.assertEqual(cfg.frame_width, 320)
        self.assertEqual(cfg.frame_height, 180)
        self.assertEqual(cfg.warmup_seconds, 0.0)
        self.assertEqual(cfg.stall_timeout_seconds, 30.0)
        self.assertEqual(cfg.log_level, LogLevel.DEBUG)
        self.assertEqual(cfg.camera_name, "Camera 01")
        self.assertEqual(cfg.timezone, "Europe/Rome")
        self.assertEqual(cfg.night_start, "21:00")
        self.assertEqual(cfg.night_end, "05:30")
        self.assertFalse(cfg.night_enabled)
        self.assertEqual(cfg.glare_pixel_threshold, 250)
        self.assertEqual(cfg.glare_rise_threshold, 0.03)
        self.assertEqual(cfg.glare_cooldown_seconds, 30.0)
        self.assertEqual(cfg.mqtt_host, "broker.local")
        self.assertEqual(cfg.mqtt_port, 8883)
        self.assertEqual(cfg.mqtt_username, "user")
        self.assertEqual(cfg.mqtt_password, "password")
        self.assertTrue(cfg.mqtt_tls)
        self.assertEqual(cfg.mqtt_ca_cert, str(ca))
        self.assertTrue(cfg.mqtt_tls_insecure)
        self.assertEqual(cfg.mqtt_client_id, "client-test")
        self.assertEqual(cfg.mqtt_topic, "home/garden/glare")
        self.assertEqual(cfg.mqtt_qos, MqttQos.EXACTLY_ONCE)
        self.assertTrue(cfg.mqtt_retain)
        self.assertEqual(cfg.mqtt_payload_format, PayloadFormat.TEXT)
        self.assertTrue(cfg.ha_discovery_enabled)
        self.assertEqual(cfg.ha_discovery_prefix, "homeassistant")

    def test_tz_env_fallback(self):
        cfg = load_config(make_env(TZ="Europe/Rome"))
        self.assertEqual(cfg.timezone, "Europe/Rome")
        cfg = load_config(make_env(TZ=":Europe/Rome"))
        self.assertEqual(cfg.timezone, "Europe/Rome")
        cfg = load_config(
            make_env(TZ="Europe/Rome", LS_TIMEZONE="America/New_York")
        )
        self.assertEqual(cfg.timezone, "America/New_York")

    def test_empty_uses_defaults(self):
        cfg = load_config(
            make_env(
                LS_RTSP_TRANSPORT="",
                LS_MQTT_HOST="  ",
                LS_MQTT_USERNAME="",
                LS_MQTT_PASSWORD="",
                LS_MQTT_TOPIC="",
            )
        )
        self.assertEqual(cfg.rtsp_transport, Transport.TCP)
        self.assertEqual(cfg.mqtt_host, "localhost")
        self.assertIsNone(cfg.mqtt_username)
        self.assertIsNone(cfg.mqtt_password)
        self.assertEqual(cfg.mqtt_topic, "lightsentinel/glare")

    def test_summary_redaction(self):
        cfg = load_config(
            make_env(
                LS_MQTT_USERNAME="user",
                LS_MQTT_PASSWORD="secretpassword",
                LS_GLARE_RISE_THRESHOLD="0.02",
            )
        )
        summary = cfg.redacted_summary()
        self.assertEqual(summary["mqtt_password"], "***")
        self.assertEqual(summary["rtsp_url"], "rtsp://***@camera.local:554/substream")
        self.assertEqual(summary["glare_rise_threshold"], 0.02)
        dumped = json.dumps(summary)
        self.assertNotIn("supersecret", dumped)
        self.assertNotIn("secretpassword", dumped)

    def test_night_disabled(self):
        cfg = load_config(make_env(LS_NIGHT_ENABLED="false"))
        self.assertFalse(cfg.night_enabled)
        cfg = load_config(make_env(LS_NIGHT_ENABLED="true"))
        self.assertTrue(cfg.night_enabled)

    def test_no_named_cameras(self):
        with self.assertRaises(ConfigError):
            load_config(
                {"LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream"}
            )


class ConfigValidationTests(unittest.TestCase):
    def assert_invalid(self, env, fragment=None):
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        if fragment is not None:
            self.assertIn(fragment, str(ctx.exception))

    def test_rtsp_url_validation(self):
        self.assert_invalid({}, "LS_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "   "}, "LS_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "http://host/stream"}, "LS_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "rtsp:///stream"}, "LS_RTSP_URL")
        self.assert_invalid(
            {"LS_RTSP_URL": "rtsp://user:supersecret@host/stream with space"},
            "LS_RTSP_URL",
        )
        try:
            load_config({"LS_RTSP_URL": "http://user:supersecret@host/stream"})
        except ConfigError as exc:
            self.assertNotIn("supersecret", str(exc))

    def test_rtsps_url_accepted(self):
        cfg = load_config({"LS_RTSP_URL": "rtsps://user:pass@host:322/stream"})
        self.assertEqual(cfg.rtsp_url, "rtsps://user:pass@host:322/stream")

    def test_numeric_validation(self):
        self.assert_invalid(make_env(LS_MQTT_PORT="abc"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_MQTT_PORT="0"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_MQTT_PORT="70000"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_SAMPLE_FPS="nan"), "LS_SAMPLE_FPS")
        self.assert_invalid(make_env(LS_SAMPLE_FPS="0"), "LS_SAMPLE_FPS")
        self.assert_invalid(make_env(LS_MQTT_TLS="maybe"), "LS_MQTT_TLS")
        self.assert_invalid(make_env(LS_NIGHT_ENABLED="maybe"), "LS_NIGHT_ENABLED")
        self.assert_invalid(
            make_env(LS_GLARE_RISE_THRESHOLD="-0.1"), "LS_GLARE_RISE_THRESHOLD"
        )
        self.assert_invalid(
            make_env(LS_GLARE_COOLDOWN_SECONDS="-1"), "LS_GLARE_COOLDOWN_SECONDS"
        )
        self.assert_invalid(
            make_env(LS_GLARE_PIXEL_THRESHOLD="256"), "LS_GLARE_PIXEL_THRESHOLD"
        )
        self.assert_invalid(make_env(LS_MQTT_QOS="3"), "LS_MQTT_QOS")
        self.assert_invalid(make_env(LS_WARMUP_SECONDS="-1"), "LS_WARMUP_SECONDS")

    def test_enum_validation(self):
        self.assert_invalid(make_env(LS_RTSP_TRANSPORT="quic"), "LS_RTSP_TRANSPORT")
        self.assert_invalid(make_env(LS_LOG_LEVEL="TRACE"), "LS_LOG_LEVEL")
        self.assert_invalid(
            make_env(LS_MQTT_PAYLOAD_FORMAT="xml"), "LS_MQTT_PAYLOAD_FORMAT"
        )

    def test_night_window_validation(self):
        self.assert_invalid(make_env(LS_NIGHT_START="25:00"), "LS_NIGHT_START")
        self.assert_invalid(make_env(LS_NIGHT_END="6"), "LS_NIGHT_END")
        self.assert_invalid(
            make_env(LS_NIGHT_START="20:00", LS_NIGHT_END="20:00"), "LS_NIGHT_END"
        )
        self.assert_invalid(make_env(LS_TIMEZONE="Mars/Olympus"), "LS_TIMEZONE")

    def test_stall_timeout_range(self):
        self.assert_invalid(
            make_env(LS_SAMPLE_FPS="0.1", LS_RTSP_STALL_TIMEOUT_SECONDS="5"),
            "LS_RTSP_STALL_TIMEOUT_SECONDS",
        )

    def test_mqtt_validation(self):
        self.assert_invalid(make_env(LS_MQTT_PASSWORD="pw"), "LS_MQTT_USERNAME")
        self.assert_invalid(make_env(LS_MQTT_TLS_INSECURE="true"), "LS_MQTT_TLS")
        self.assert_invalid(
            make_env(LS_MQTT_CA_CERT="/nonexistent/ca.pem"), "LS_MQTT_CA_CERT"
        )
        self.assert_invalid(make_env(LS_MQTT_TOPIC="a/#"), "LS_MQTT_TOPIC")
        self.assert_invalid(make_env(LS_MQTT_TOPIC="a/+/b"), "LS_MQTT_TOPIC")

    def test_empty_topic_defaults(self):
        cfg = load_config(
            make_env(
                LS_MQTT_TOPIC="",
                LS_HA_DISCOVERY_ENABLED="true",
                LS_HA_DISCOVERY_PREFIX="",
            )
        )
        self.assertEqual(cfg.mqtt_topic, "lightsentinel/glare")
        self.assertEqual(cfg.ha_discovery_prefix, "homeassistant")


if __name__ == "__main__":
    unittest.main()
