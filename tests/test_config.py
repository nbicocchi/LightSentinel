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
        self.camera = self.cfg.cameras[0]

    def test_stream_defaults(self):
        self.assertEqual(len(self.cfg.cameras), 1)
        self.assertEqual(self.camera.rtsp_url, BASE_RTSP)
        self.assertEqual(self.camera.rtsp_transport, Transport.TCP)
        self.assertEqual(self.camera.sample_fps, 1.0)
        self.assertEqual(self.camera.frame_width, 160)
        self.assertEqual(self.camera.frame_height, 90)
        self.assertEqual(self.camera.warmup_seconds, 8.0)
        self.assertEqual(self.camera.stall_timeout_seconds, 15.0)
        self.assertEqual(self.cfg.log_level, LogLevel.INFO)
        self.assertEqual(self.camera.name, "camera")

    def test_night_defaults(self):
        self.assertEqual(self.cfg.timezone, "UTC")
        self.assertIsNone(self.cfg.location_lat)
        self.assertIsNone(self.cfg.location_lon)
        self.assertFalse(self.cfg.use_sun_schedule)
        self.assertEqual(self.cfg.night_start, "20:00")
        self.assertEqual(self.cfg.night_end, "06:00")
        self.assertEqual(self.cfg.night_padding_minutes, 0)
        self.assertTrue(self.cfg.night_enabled)

    def test_detection_defaults(self):
        self.assertEqual(self.camera.glare_pixel_threshold, 235)
        self.assertEqual(self.camera.glare_blob_ratio_threshold, 0.01)
        self.assertEqual(self.camera.glare_max_color_ratio, 0.02)
        self.assertEqual(self.camera.glare_on_seconds, 2.0)
        self.assertEqual(self.camera.glare_off_seconds, 1.0)

    def test_mqtt_defaults(self):
        self.assertEqual(self.cfg.mqtt_host, "localhost")
        self.assertEqual(self.cfg.mqtt_port, 1883)
        self.assertIsNone(self.cfg.mqtt_username)
        self.assertIsNone(self.cfg.mqtt_password)
        self.assertFalse(self.cfg.mqtt_tls)
        self.assertIsNone(self.cfg.mqtt_ca_cert)
        self.assertFalse(self.cfg.mqtt_tls_insecure)
        self.assertEqual(self.camera.mqtt_topic, "lightsentinel/glare")
        self.assertEqual(self.camera.mqtt_qos, MqttQos.AT_LEAST_ONCE)
        self.assertFalse(self.camera.mqtt_retain)
        self.assertEqual(self.camera.mqtt_payload_format, PayloadFormat.JSON)
        self.assertTrue(self.camera.mqtt_client_id.startswith("lightsentinel-camera-"))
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
                    LS_LOCATION_LAT="45.07",
                    LS_LOCATION_LON="7.69",
                    LS_NIGHT_START="21:00",
                    LS_NIGHT_END="5:30",
                    LS_NIGHT_PADDING_MIN="45",
                    LS_GLARE_PIXEL_THRESHOLD="250",
                    LS_GLARE_BLOB_RATIO_THRESHOLD="0.35",
                    LS_GLARE_MAX_COLOR_RATIO="0.25",
                    LS_GLARE_ON_SECONDS="1.5",
                    LS_GLARE_OFF_SECONDS="10",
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
        camera = cfg.cameras[0]
        self.assertEqual(camera.rtsp_transport, Transport.UDP)
        self.assertEqual(camera.sample_fps, 0.5)
        self.assertEqual(camera.frame_width, 320)
        self.assertEqual(camera.frame_height, 180)
        self.assertEqual(camera.warmup_seconds, 0.0)
        self.assertEqual(camera.stall_timeout_seconds, 30.0)
        self.assertEqual(cfg.log_level, LogLevel.DEBUG)
        self.assertEqual(camera.name, "Camera 01")
        self.assertEqual(cfg.timezone, "Europe/Rome")
        self.assertTrue(cfg.use_sun_schedule)
        self.assertEqual(cfg.location_lat, 45.07)
        self.assertEqual(cfg.location_lon, 7.69)
        self.assertEqual(cfg.night_start, "21:00")
        self.assertEqual(cfg.night_end, "05:30")
        self.assertEqual(cfg.night_padding_minutes, 45)
        self.assertEqual(camera.glare_pixel_threshold, 250)
        self.assertEqual(camera.glare_blob_ratio_threshold, 0.35)
        self.assertEqual(camera.glare_max_color_ratio, 0.25)
        self.assertEqual(camera.glare_on_seconds, 1.5)
        self.assertEqual(camera.glare_off_seconds, 10.0)
        self.assertEqual(cfg.mqtt_host, "broker.local")
        self.assertEqual(cfg.mqtt_port, 8883)
        self.assertEqual(cfg.mqtt_username, "user")
        self.assertEqual(cfg.mqtt_password, "password")
        self.assertTrue(cfg.mqtt_tls)
        self.assertEqual(cfg.mqtt_ca_cert, str(ca))
        self.assertTrue(cfg.mqtt_tls_insecure)
        self.assertEqual(camera.mqtt_client_id, "client-test")
        self.assertEqual(camera.mqtt_topic, "home/garden/glare")
        self.assertEqual(camera.mqtt_qos, MqttQos.EXACTLY_ONCE)
        self.assertTrue(camera.mqtt_retain)
        self.assertEqual(camera.mqtt_payload_format, PayloadFormat.TEXT)
        self.assertTrue(cfg.ha_discovery_enabled)
        self.assertEqual(cfg.ha_discovery_prefix, "homeassistant")

    def test_night_disabled(self):
        cfg = load_config(make_env(LS_NIGHT_ENABLED="false"))
        self.assertFalse(cfg.night_enabled)
        cfg = load_config(make_env(LS_NIGHT_ENABLED="true"))
        self.assertTrue(cfg.night_enabled)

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
                LS_LOCATION_LAT="",
                LS_LOCATION_LON="",
                LS_MQTT_TOPIC="",
            )
        )
        camera = cfg.cameras[0]
        self.assertEqual(camera.rtsp_transport, Transport.TCP)
        self.assertEqual(cfg.mqtt_host, "localhost")
        self.assertIsNone(cfg.mqtt_username)
        self.assertIsNone(cfg.mqtt_password)
        self.assertIsNone(cfg.location_lat)
        self.assertEqual(camera.mqtt_topic, "lightsentinel/glare")

    def test_summary_redaction(self):
        cfg = load_config(
            make_env(
                LS_MQTT_USERNAME="user",
                LS_MQTT_PASSWORD="secretpassword",
                LS_GLARE_BLOB_RATIO_THRESHOLD="0.02",
            )
        )
        summary = cfg.redacted_summary()
        camera = summary["cameras"][0]
        self.assertEqual(summary["mqtt_password"], "***")
        self.assertEqual(camera["rtsp_url"], "rtsp://***@camera.local:554/substream")
        self.assertEqual(camera["glare_blob_ratio_threshold"], 0.02)
        dumped = json.dumps(summary)
        self.assertNotIn("supersecret", dumped)
        self.assertNotIn("secretpassword", dumped)


class MultiCameraTests(unittest.TestCase):
    def test_named_cameras(self):
        cfg = load_config(
            make_env(
                LS_CAMERA_FRONT_RTSP_URL="rtsp://front.local/stream",
                LS_CAMERA_FRONT_NAME="Front door",
                LS_CAMERA_FRONT_GLARE_BLOB_RATIO_THRESHOLD="0.02",
                LS_CAMERA_FRONT_MQTT_TOPIC="custom/front",
                LS_CAMERA_BACK_RTSP_URL="rtsp://back.local/stream",
                LS_GLARE_ON_SECONDS="3",
                LS_MQTT_QOS="2",
            )
        )
        cameras = {camera.camera_id: camera for camera in cfg.cameras}
        self.assertEqual(list(cameras), ["camera", "BACK", "FRONT"])

        # Legacy camera keeps single-camera defaults.
        legacy = cameras["camera"]
        self.assertEqual(legacy.mqtt_topic, "lightsentinel/glare")
        self.assertEqual(legacy.glare_blob_ratio_threshold, 0.01)

        # Per-camera overrides win; global defaults apply elsewhere.
        front = cameras["FRONT"]
        self.assertEqual(front.name, "Front door")
        self.assertEqual(front.mqtt_topic, "custom/front")
        self.assertEqual(front.glare_blob_ratio_threshold, 0.02)
        self.assertEqual(front.glare_on_seconds, 3.0)
        self.assertEqual(front.mqtt_qos, MqttQos.EXACTLY_ONCE)

        back = cameras["BACK"]
        self.assertEqual(back.name, "BACK")
        self.assertEqual(back.mqtt_topic, "lightsentinel/back/glare")
        self.assertEqual(back.glare_blob_ratio_threshold, 0.01)
        self.assertEqual(back.glare_on_seconds, 3.0)

        client_ids = {camera.mqtt_client_id for camera in cfg.cameras}
        self.assertEqual(len(client_ids), 3)
        self.assertTrue(front.mqtt_client_id.startswith("lightsentinel-front-"))
        self.assertTrue(back.mqtt_client_id.startswith("lightsentinel-back-"))

    def test_named_only(self):
        cfg = load_config(
            {
                "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
                "LS_CAMERA_FRONT_NAME": "Front",
                "LS_CAMERA_BACK_RTSP_URL": "rtsp://back.local/stream",
            }
        )
        cameras = {camera.camera_id: camera for camera in cfg.cameras}
        self.assertEqual(set(cameras), {"FRONT", "BACK"})
        self.assertEqual(cameras["FRONT"].name, "Front")
        self.assertEqual(cameras["FRONT"].mqtt_topic, "lightsentinel/front/glare")
        self.assertEqual(cameras["BACK"].name, "BACK")
        self.assertEqual(cameras["BACK"].mqtt_topic, "lightsentinel/back/glare")

    def test_per_camera_defaults(self):
        cfg = load_config(
            {
                "LS_SAMPLE_FPS": "2",
                "LS_FRAME_WIDTH": "320",
                "LS_GLARE_PIXEL_THRESHOLD": "200",
                "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
                "LS_CAMERA_FRONT_FRAME_WIDTH": "640",
                "LS_CAMERA_FRONT_SAMPLE_FPS": "0.5",
                "LS_CAMERA_FRONT_MQTT_PAYLOAD_FORMAT": "text",
            }
        )
        front = cfg.cameras[0]
        self.assertEqual(front.sample_fps, 0.5)
        self.assertEqual(front.frame_width, 640)
        self.assertEqual(front.frame_height, 90)
        self.assertEqual(front.glare_pixel_threshold, 200)
        self.assertEqual(front.mqtt_payload_format, PayloadFormat.TEXT)

    def test_unknown_field(self):
        env = {
            "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
            "LS_CAMERA_FRONT_BOGUS": "1",
        }
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("LS_CAMERA_FRONT_BOGUS", str(ctx.exception))

    def test_missing_camera_url(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config({"LS_CAMERA_FRONT_NAME": "Front"})
        self.assertIn("LS_CAMERA_FRONT_RTSP_URL", str(ctx.exception))

    def test_duplicate_topic(self):
        env = {
            "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
            "LS_CAMERA_FRONT_MQTT_TOPIC": "same/topic",
            "LS_CAMERA_BACK_RTSP_URL": "rtsp://back.local/stream",
            "LS_CAMERA_BACK_MQTT_TOPIC": "same/topic",
        }
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("duplicate MQTT topic", str(ctx.exception))

    def test_duplicate_camera_id(self):
        env = make_env(
            LS_CAMERA_NAME="FRONT",
            LS_CAMERA_FRONT_RTSP_URL="rtsp://front.local/stream",
        )
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("duplicate camera id", str(ctx.exception))

    def test_global_topic_rejected(self):
        env = {
            "LS_MQTT_TOPIC": "global/topic",
            "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
        }
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("LS_MQTT_TOPIC", str(ctx.exception))

    def test_camera_topic_wildcard(self):
        env = {
            "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
            "LS_CAMERA_FRONT_MQTT_TOPIC": "bad/#",
        }
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("LS_CAMERA_FRONT_MQTT_TOPIC", str(ctx.exception))

    def test_low_fps_stall_check(self):
        env = {
            "LS_CAMERA_FRONT_RTSP_URL": "rtsp://front.local/stream",
            "LS_CAMERA_FRONT_SAMPLE_FPS": "0.1",
            "LS_CAMERA_FRONT_RTSP_STALL_TIMEOUT_SECONDS": "5",
        }
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        self.assertIn("LS_CAMERA_FRONT_RTSP_STALL_TIMEOUT_SECONDS", str(ctx.exception))

    def test_explicit_client_id(self):
        cfg = load_config(
            make_env(
                LS_MQTT_CLIENT_ID="base-client",
                LS_CAMERA_FRONT_RTSP_URL="rtsp://front.local/stream",
            )
        )
        cameras = {camera.camera_id: camera for camera in cfg.cameras}
        self.assertEqual(cameras["camera"].mqtt_client_id, "base-client")
        self.assertEqual(cameras["FRONT"].mqtt_client_id, "base-client-front")


class ConfigValidationTests(unittest.TestCase):
    def assert_invalid(self, env, fragment=None):
        with self.assertRaises(ConfigError) as ctx:
            load_config(env)
        if fragment is not None:
            self.assertIn(fragment, str(ctx.exception))

    def test_rtsp_url_validation(self):
        self.assert_invalid({}, "LS_CAMERA_<ID>_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "   "}, "LS_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "http://host/stream"}, "LS_RTSP_URL")
        self.assert_invalid({"LS_RTSP_URL": "rtsp:///stream"}, "LS_RTSP_URL")
        self.assert_invalid(
            {"LS_RTSP_URL": "rtsp://user:supersecret@host/stream with space"},
            "LS_RTSP_URL",
        )
        # Credentials must not leak into error messages.
        try:
            load_config({"LS_RTSP_URL": "http://user:supersecret@host/stream"})
        except ConfigError as exc:
            self.assertNotIn("supersecret", str(exc))

    def test_rtsps_url_accepted(self):
        cfg = load_config({"LS_RTSP_URL": "rtsps://user:pass@host:322/stream"})
        self.assertEqual(cfg.cameras[0].rtsp_url, "rtsps://user:pass@host:322/stream")

    def test_numeric_validation(self):
        self.assert_invalid(make_env(LS_MQTT_PORT="abc"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_MQTT_PORT="0"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_MQTT_PORT="70000"), "LS_MQTT_PORT")
        self.assert_invalid(make_env(LS_SAMPLE_FPS="nan"), "LS_SAMPLE_FPS")
        self.assert_invalid(make_env(LS_SAMPLE_FPS="0"), "LS_SAMPLE_FPS")
        self.assert_invalid(make_env(LS_MQTT_TLS="maybe"), "LS_MQTT_TLS")
        self.assert_invalid(make_env(LS_NIGHT_ENABLED="maybe"), "LS_NIGHT_ENABLED")
        self.assert_invalid(make_env(LS_NIGHT_PADDING_MIN="-5"), "LS_NIGHT_PADDING_MIN")
        self.assert_invalid(
            make_env(LS_GLARE_BLOB_RATIO_THRESHOLD="1.5"),
            "LS_GLARE_BLOB_RATIO_THRESHOLD",
        )
        self.assert_invalid(
            make_env(LS_GLARE_MAX_COLOR_RATIO="1.5"),
            "LS_GLARE_MAX_COLOR_RATIO",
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
        self.assert_invalid(
            make_env(LS_NIGHT_START="20:00", LS_NIGHT_END="06:00", LS_LOCATION_LAT="45"),
            "LOCATION_LAT",
        )
        self.assert_invalid(
            make_env(LS_LOCATION_LAT="95", LS_LOCATION_LON="9"), "LOCATION_LAT"
        )
        self.assert_invalid(
            make_env(LS_LOCATION_LAT="45", LS_LOCATION_LON="abc"), "LOCATION_LON"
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
        self.assertEqual(cfg.cameras[0].mqtt_topic, "lightsentinel/glare")
        self.assertEqual(cfg.ha_discovery_prefix, "homeassistant")


if __name__ == "__main__":
    unittest.main()
