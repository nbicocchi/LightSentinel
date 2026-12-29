"""Configuration: internal defaults overridden by LS_* environment variables."""

from __future__ import annotations

import math
import os
import re
import socket
import urllib.parse
from dataclasses import dataclass
from enum import Enum, IntEnum, StrEnum
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .night import (
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_START,
    NightScheduleError,
    parse_hhmm,
)
from .redact import redact_rtsp_url

PREFIX = "LS_"
_CLIENT_ID_PART_MAX = 24
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "y"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", "n"})
_MQTT_WILDCARDS = ("+", "#", "\x00")


class ConfigError(ValueError):
    """Missing or invalid configuration value."""


class Transport(StrEnum):
    TCP = "tcp"
    UDP = "udp"


class PayloadFormat(StrEnum):
    JSON = "json"
    TEXT = "text"


class MqttQos(IntEnum):
    AT_MOST_ONCE = 0
    AT_LEAST_ONCE = 1
    EXACTLY_ONCE = 2


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class _FlagDefault(Enum):
    OFF = False
    ON = True


# Environment variable names (part of the configuration contract).
ENV_RTSP_URL = f"{PREFIX}RTSP_URL"
ENV_RTSP_TRANSPORT = f"{PREFIX}RTSP_TRANSPORT"
ENV_SAMPLE_FPS = f"{PREFIX}SAMPLE_FPS"
ENV_FRAME_WIDTH = f"{PREFIX}FRAME_WIDTH"
ENV_FRAME_HEIGHT = f"{PREFIX}FRAME_HEIGHT"
ENV_WARMUP_SECONDS = f"{PREFIX}WARMUP_SECONDS"
ENV_STALL_TIMEOUT = f"{PREFIX}RTSP_STALL_TIMEOUT_SECONDS"
ENV_LOG_LEVEL = f"{PREFIX}LOG_LEVEL"
ENV_CAMERA_NAME = f"{PREFIX}CAMERA_NAME"
ENV_TIMEZONE = f"{PREFIX}TIMEZONE"
ENV_NIGHT_START = f"{PREFIX}NIGHT_START"
ENV_NIGHT_END = f"{PREFIX}NIGHT_END"
ENV_NIGHT_ENABLED = f"{PREFIX}NIGHT_ENABLED"
ENV_GLARE_PIXEL = f"{PREFIX}GLARE_PIXEL_THRESHOLD"
ENV_GLARE_RISE = f"{PREFIX}GLARE_RISE_THRESHOLD"
ENV_GLARE_COOLDOWN = f"{PREFIX}GLARE_COOLDOWN_SECONDS"
ENV_MQTT_HOST = f"{PREFIX}MQTT_HOST"
ENV_MQTT_PORT = f"{PREFIX}MQTT_PORT"
ENV_MQTT_USERNAME = f"{PREFIX}MQTT_USERNAME"
ENV_MQTT_PASSWORD = f"{PREFIX}MQTT_PASSWORD"
ENV_MQTT_TLS = f"{PREFIX}MQTT_TLS"
ENV_MQTT_CA_CERT = f"{PREFIX}MQTT_CA_CERT"
ENV_MQTT_INSECURE = f"{PREFIX}MQTT_TLS_INSECURE"
ENV_MQTT_CLIENT_ID = f"{PREFIX}MQTT_CLIENT_ID"
ENV_MQTT_TOPIC = f"{PREFIX}MQTT_TOPIC"
ENV_MQTT_QOS = f"{PREFIX}MQTT_QOS"
ENV_MQTT_RETAIN = f"{PREFIX}MQTT_RETAIN"
ENV_MQTT_FORMAT = f"{PREFIX}MQTT_PAYLOAD_FORMAT"
ENV_HA_ENABLED = f"{PREFIX}HA_DISCOVERY_ENABLED"
ENV_HA_PREFIX = f"{PREFIX}HA_DISCOVERY_PREFIX"

# Defaults shared by the dataclass and the environment loader.
DEFAULT_RTSP_TRANSPORT = Transport.TCP
DEFAULT_SAMPLE_FPS = 1.0
DEFAULT_FRAME_WIDTH = 160
DEFAULT_FRAME_HEIGHT = 90
DEFAULT_WARMUP_SECONDS = 8.0
DEFAULT_STALL_TIMEOUT_SECONDS = 15.0
DEFAULT_LOG_LEVEL = LogLevel.INFO
DEFAULT_CAMERA_NAME = "camera"
DEFAULT_TIMEZONE = "UTC"
DEFAULT_GLARE_PIXEL_THRESHOLD = 235
DEFAULT_GLARE_RISE_THRESHOLD = 0.005
DEFAULT_GLARE_COOLDOWN_SECONDS = 60.0
DEFAULT_MQTT_HOST = "localhost"
DEFAULT_MQTT_PORT = 1883
DEFAULT_MQTT_CLIENT_ID = "lightsentinel"
DEFAULT_MQTT_TOPIC = "lightsentinel/glare"
DEFAULT_MQTT_QOS = MqttQos.AT_LEAST_ONCE
DEFAULT_MQTT_RETAIN = False
DEFAULT_MQTT_PAYLOAD_FORMAT = PayloadFormat.JSON
DEFAULT_HA_PREFIX = "homeassistant"

# Validation ranges.
RANGE_SAMPLE_FPS = (0.1, 10.0)
RANGE_FRAME_WIDTH = (16, 1920)
RANGE_FRAME_HEIGHT = (16, 1080)
RANGE_WARMUP_SECONDS = (0.0, 600.0)
RANGE_STALL_TIMEOUT = (2.0, 3600.0)
RANGE_GLARE_PIXEL = (0, 255)
RANGE_GLARE_RATIO = (0.0, 1.0)
RANGE_GLARE_COOLDOWN = (0.0, 86400.0)
RANGE_MQTT_PORT = (1, 65535)


@dataclass(frozen=True)
class Config:
    rtsp_url: str
    rtsp_transport: Transport = DEFAULT_RTSP_TRANSPORT
    sample_fps: float = DEFAULT_SAMPLE_FPS
    frame_width: int = DEFAULT_FRAME_WIDTH
    frame_height: int = DEFAULT_FRAME_HEIGHT
    warmup_seconds: float = DEFAULT_WARMUP_SECONDS
    stall_timeout_seconds: float = DEFAULT_STALL_TIMEOUT_SECONDS
    log_level: LogLevel = DEFAULT_LOG_LEVEL
    camera_name: str = DEFAULT_CAMERA_NAME
    timezone: str = DEFAULT_TIMEZONE
    night_start: str = DEFAULT_NIGHT_START
    night_end: str = DEFAULT_NIGHT_END
    night_enabled: bool = True
    glare_pixel_threshold: int = DEFAULT_GLARE_PIXEL_THRESHOLD
    glare_rise_threshold: float = DEFAULT_GLARE_RISE_THRESHOLD
    glare_cooldown_seconds: float = DEFAULT_GLARE_COOLDOWN_SECONDS
    mqtt_host: str = DEFAULT_MQTT_HOST
    mqtt_port: int = DEFAULT_MQTT_PORT
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_tls: bool = False
    mqtt_ca_cert: str | None = None
    mqtt_tls_insecure: bool = False
    mqtt_client_id: str = DEFAULT_MQTT_CLIENT_ID
    mqtt_topic: str = DEFAULT_MQTT_TOPIC
    mqtt_qos: MqttQos = DEFAULT_MQTT_QOS
    mqtt_retain: bool = DEFAULT_MQTT_RETAIN
    mqtt_payload_format: PayloadFormat = DEFAULT_MQTT_PAYLOAD_FORMAT
    ha_discovery_enabled: bool = False
    ha_discovery_prefix: str = DEFAULT_HA_PREFIX

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def redacted_summary(self) -> dict[str, Any]:
        """Configuration safe for logs: no URL credentials, no password."""
        return {
            "rtsp_url": redact_rtsp_url(self.rtsp_url),
            "rtsp_transport": self.rtsp_transport,
            "sample_fps": self.sample_fps,
            "frame_width": self.frame_width,
            "frame_height": self.frame_height,
            "warmup_seconds": self.warmup_seconds,
            "stall_timeout_seconds": self.stall_timeout_seconds,
            "log_level": self.log_level,
            "camera_name": self.camera_name,
            "timezone": self.timezone,
            "night_start": self.night_start,
            "night_end": self.night_end,
            "night_enabled": self.night_enabled,
            "glare_pixel_threshold": self.glare_pixel_threshold,
            "glare_rise_threshold": self.glare_rise_threshold,
            "glare_cooldown_seconds": self.glare_cooldown_seconds,
            "mqtt_host": self.mqtt_host,
            "mqtt_port": self.mqtt_port,
            "mqtt_username": self.mqtt_username,
            "mqtt_password": "***" if self.mqtt_password else None,
            "mqtt_tls": self.mqtt_tls,
            "mqtt_ca_cert": self.mqtt_ca_cert,
            "mqtt_tls_insecure": self.mqtt_tls_insecure,
            "mqtt_client_id": self.mqtt_client_id,
            "mqtt_topic": self.mqtt_topic,
            "mqtt_qos": self.mqtt_qos,
            "mqtt_retain": self.mqtt_retain,
            "mqtt_payload_format": self.mqtt_payload_format,
            "ha_discovery_enabled": self.ha_discovery_enabled,
            "ha_discovery_prefix": self.ha_discovery_prefix,
        }


def _raw(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _env_str(environ: Mapping[str, str], name: str, default: str) -> str:
    value = _raw(environ, name)
    return default if value is None else value


def _env_int(
    environ: Mapping[str, str],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw = _raw(environ, name)
    if raw is None:
        return default

    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None

    if not (minimum <= value <= maximum):
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


def _env_float(
    environ: Mapping[str, str],
    name: str,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    raw = _raw(environ, name)
    if raw is None:
        return default

    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None

    if not math.isfinite(value) or not (minimum <= value <= maximum):
        raise ConfigError(f"{name} must be between {minimum:g} and {maximum:g}")
    return value


def _env_flag(
    environ: Mapping[str, str],
    name: str,
    default: _FlagDefault = _FlagDefault.OFF,
) -> bool:
    raw = _raw(environ, name)
    if raw is None:
        return bool(default.value)

    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise ConfigError(
        f"{name} must be a boolean (true/false, 1/0, yes/no, on/off)"
    )


def _env_enum(environ: Mapping[str, str], name: str, enum_type, default):
    raw = _raw(environ, name)
    if raw is None:
        return default

    normalized = raw.lower()
    for member in enum_type:
        if str(member.value).lower() == normalized:
            return member

    choices = ", ".join(str(member.value) for member in enum_type)
    raise ConfigError(f"{name} must be one of: {choices}")


def _validate_rtsp_url(url: str) -> str:
    if any(ch.isspace() for ch in url):
        raise ConfigError(f"{ENV_RTSP_URL} is invalid: contains whitespace")

    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        raise ConfigError(f"{ENV_RTSP_URL} is invalid") from None

    if parsed.scheme.lower() not in {"rtsp", "rtsps"} or not parsed.netloc:
        raise ConfigError(f"{ENV_RTSP_URL} must be a valid rtsp:// or rtsps:// URL")
    return url


def _parse_topic(environ: Mapping[str, str], name: str, default: str) -> str:
    topic = _env_str(environ, name, default)
    if any(ch in topic for ch in _MQTT_WILDCARDS):
        raise ConfigError(f"{name} must not contain wildcards or null")
    return topic


def _resolve_timezone(environ: Mapping[str, str]) -> str:
    tz_name = _raw(environ, ENV_TIMEZONE)
    if tz_name is None:
        tz_env = environ.get("TZ", "").strip()
        tz_name = tz_env.lstrip(":") if tz_env else DEFAULT_TIMEZONE

    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(
            f"{ENV_TIMEZONE} is invalid: {tz_name!r} (use an IANA name, e.g. Europe/Rome)"
        ) from None
    return tz_name


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or DEFAULT_CAMERA_NAME


def _default_client_id(camera_name: str) -> str:
    host = _slugify(socket.gethostname())[:_CLIENT_ID_PART_MAX]
    cam = _slugify(camera_name)[:_CLIENT_ID_PART_MAX]
    return f"{DEFAULT_MQTT_CLIENT_ID}-{cam}-{host}-{os.getpid()}"


def _parse_hhmm_env(environ: Mapping[str, str], name: str, default: str) -> str:
    raw = _env_str(environ, name, default)
    try:
        parsed = parse_hhmm(raw)
    except NightScheduleError:
        raise ConfigError(f"{name} must be a time in HH:MM (00:00-23:59)") from None
    return f"{parsed.hour:02d}:{parsed.minute:02d}"


def load_config(environ: Mapping[str, str] | None = None) -> Config:
    """Build configuration from environment variables, applying defaults."""
    env: Mapping[str, str] = os.environ if environ is None else environ

    # Stream URL is the only required setting.
    rtsp_url = _raw(env, ENV_RTSP_URL)
    if rtsp_url is None:
        raise ConfigError(f"{ENV_RTSP_URL} is required")
    rtsp_url = _validate_rtsp_url(rtsp_url)

    rtsp_transport = _env_enum(
        env, ENV_RTSP_TRANSPORT, Transport, DEFAULT_RTSP_TRANSPORT
    )
    sample_fps = _env_float(env, ENV_SAMPLE_FPS, DEFAULT_SAMPLE_FPS, *RANGE_SAMPLE_FPS)
    frame_width = _env_int(env, ENV_FRAME_WIDTH, DEFAULT_FRAME_WIDTH, *RANGE_FRAME_WIDTH)
    frame_height = _env_int(
        env, ENV_FRAME_HEIGHT, DEFAULT_FRAME_HEIGHT, *RANGE_FRAME_HEIGHT
    )
    warmup_seconds = _env_float(
        env, ENV_WARMUP_SECONDS, DEFAULT_WARMUP_SECONDS, *RANGE_WARMUP_SECONDS
    )
    stall_timeout_seconds = _env_float(
        env, ENV_STALL_TIMEOUT, DEFAULT_STALL_TIMEOUT_SECONDS, *RANGE_STALL_TIMEOUT
    )
    frame_interval = 1.0 / sample_fps
    if stall_timeout_seconds <= frame_interval:
        raise ConfigError(
            f"{ENV_STALL_TIMEOUT} must exceed the frame interval "
            f"(1 / {ENV_SAMPLE_FPS} = {frame_interval:.2f}s)"
        )

    log_level = _env_enum(env, ENV_LOG_LEVEL, LogLevel, DEFAULT_LOG_LEVEL)
    camera_name = _env_str(env, ENV_CAMERA_NAME, DEFAULT_CAMERA_NAME)

    # Night window: explicit local start/end hours.
    timezone = _resolve_timezone(env)
    night_start = _parse_hhmm_env(env, ENV_NIGHT_START, DEFAULT_NIGHT_START)
    night_end = _parse_hhmm_env(env, ENV_NIGHT_END, DEFAULT_NIGHT_END)
    if night_start == night_end:
        raise ConfigError(f"{ENV_NIGHT_START} and {ENV_NIGHT_END} must differ")
    night_enabled = _env_flag(env, ENV_NIGHT_ENABLED, _FlagDefault.ON)

    # Glare detection.
    glare_pixel_threshold = _env_int(
        env, ENV_GLARE_PIXEL, DEFAULT_GLARE_PIXEL_THRESHOLD, *RANGE_GLARE_PIXEL
    )
    glare_rise_threshold = _env_float(
        env, ENV_GLARE_RISE, DEFAULT_GLARE_RISE_THRESHOLD, *RANGE_GLARE_RATIO
    )
    glare_cooldown_seconds = _env_float(
        env, ENV_GLARE_COOLDOWN, DEFAULT_GLARE_COOLDOWN_SECONDS, *RANGE_GLARE_COOLDOWN
    )

    # MQTT connection and Home Assistant discovery.
    mqtt_host = _env_str(env, ENV_MQTT_HOST, DEFAULT_MQTT_HOST)
    mqtt_port = _env_int(env, ENV_MQTT_PORT, DEFAULT_MQTT_PORT, *RANGE_MQTT_PORT)
    mqtt_username = _raw(env, ENV_MQTT_USERNAME)
    mqtt_password = _raw(env, ENV_MQTT_PASSWORD)
    if mqtt_password is not None and mqtt_username is None:
        raise ConfigError(f"{ENV_MQTT_PASSWORD} requires {ENV_MQTT_USERNAME}")

    mqtt_tls = _env_flag(env, ENV_MQTT_TLS)
    mqtt_ca_cert = _raw(env, ENV_MQTT_CA_CERT)
    if mqtt_ca_cert is not None and not Path(mqtt_ca_cert).is_file():
        raise ConfigError(f"{ENV_MQTT_CA_CERT}: file not found ({mqtt_ca_cert})")
    mqtt_tls_insecure = _env_flag(env, ENV_MQTT_INSECURE)
    if mqtt_tls_insecure and not mqtt_tls:
        raise ConfigError(f"{ENV_MQTT_INSECURE} requires {ENV_MQTT_TLS}=true")

    mqtt_client_id = _env_str(
        env, ENV_MQTT_CLIENT_ID, _default_client_id(camera_name)
    )
    mqtt_topic = _parse_topic(env, ENV_MQTT_TOPIC, DEFAULT_MQTT_TOPIC)
    mqtt_qos = _env_enum(env, ENV_MQTT_QOS, MqttQos, DEFAULT_MQTT_QOS)
    mqtt_retain = _env_flag(env, ENV_MQTT_RETAIN)
    mqtt_payload_format = _env_enum(
        env, ENV_MQTT_FORMAT, PayloadFormat, DEFAULT_MQTT_PAYLOAD_FORMAT
    )

    ha_discovery_enabled = _env_flag(env, ENV_HA_ENABLED)
    ha_discovery_prefix = _env_str(
        env, ENV_HA_PREFIX, DEFAULT_HA_PREFIX
    ).rstrip("/")
    if ha_discovery_enabled and (
        not ha_discovery_prefix
        or any(ch in ha_discovery_prefix for ch in _MQTT_WILDCARDS)
    ):
        raise ConfigError(f"{ENV_HA_PREFIX} is invalid")

    return Config(
        rtsp_url=rtsp_url,
        rtsp_transport=rtsp_transport,
        sample_fps=sample_fps,
        frame_width=frame_width,
        frame_height=frame_height,
        warmup_seconds=warmup_seconds,
        stall_timeout_seconds=stall_timeout_seconds,
        log_level=log_level,
        camera_name=camera_name,
        timezone=timezone,
        night_start=night_start,
        night_end=night_end,
        night_enabled=night_enabled,
        glare_pixel_threshold=glare_pixel_threshold,
        glare_rise_threshold=glare_rise_threshold,
        glare_cooldown_seconds=glare_cooldown_seconds,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        mqtt_username=mqtt_username,
        mqtt_password=mqtt_password,
        mqtt_tls=mqtt_tls,
        mqtt_ca_cert=mqtt_ca_cert,
        mqtt_tls_insecure=mqtt_tls_insecure,
        mqtt_client_id=mqtt_client_id,
        mqtt_topic=mqtt_topic,
        mqtt_qos=mqtt_qos,
        mqtt_retain=mqtt_retain,
        mqtt_payload_format=mqtt_payload_format,
        ha_discovery_enabled=ha_discovery_enabled,
        ha_discovery_prefix=ha_discovery_prefix,
    )
