"""Configuration: internal defaults overridden by LS_* environment variables.

Single camera (legacy): LS_RTSP_URL + optional LS_CAMERA_NAME/LS_MQTT_TOPIC.
Multiple cameras: LS_CAMERA_<ID>_RTSP_URL, plus optional per-camera overrides
such as LS_CAMERA_<ID>_NAME and LS_CAMERA_<ID>_MQTT_TOPIC. Unprefixed
analysis/detection/MQTT-payload settings act as defaults for every camera.
"""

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
    DEFAULT_NIGHT_PADDING_MINUTES,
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
_CAMERA_ENV_RE = re.compile(rf"^{re.escape(PREFIX)}CAMERA_([A-Za-z0-9]+)_(.+)$")
_CAMERA_FIELDS = frozenset(
    {
        "NAME",
        "RTSP_URL",
        "RTSP_TRANSPORT",
        "SAMPLE_FPS",
        "FRAME_WIDTH",
        "FRAME_HEIGHT",
        "WARMUP_SECONDS",
        "RTSP_STALL_TIMEOUT_SECONDS",
        "GLARE_PIXEL_THRESHOLD",
        "GLARE_BLOB_RATIO_THRESHOLD",
        "GLARE_MAX_COLOR_RATIO",
        "GLARE_ON_SECONDS",
        "GLARE_OFF_SECONDS",
        "MQTT_TOPIC",
        "MQTT_QOS",
        "MQTT_RETAIN",
        "MQTT_PAYLOAD_FORMAT",
    }
)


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
ENV_LOCATION_LAT = f"{PREFIX}LOCATION_LAT"
ENV_LOCATION_LON = f"{PREFIX}LOCATION_LON"
ENV_NIGHT_START = f"{PREFIX}NIGHT_START"
ENV_NIGHT_END = f"{PREFIX}NIGHT_END"
ENV_NIGHT_PADDING = f"{PREFIX}NIGHT_PADDING_MIN"
ENV_NIGHT_ENABLED = f"{PREFIX}NIGHT_ENABLED"
ENV_GLARE_PIXEL = f"{PREFIX}GLARE_PIXEL_THRESHOLD"
ENV_GLARE_BLOB = f"{PREFIX}GLARE_BLOB_RATIO_THRESHOLD"
ENV_GLARE_MAX_COLOR = f"{PREFIX}GLARE_MAX_COLOR_RATIO"
ENV_GLARE_ON = f"{PREFIX}GLARE_ON_SECONDS"
ENV_GLARE_OFF = f"{PREFIX}GLARE_OFF_SECONDS"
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

# Defaults shared by the dataclasses and the environment loader.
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
DEFAULT_GLARE_BLOB_RATIO_THRESHOLD = 0.01
DEFAULT_GLARE_MAX_COLOR_RATIO = 0.02
DEFAULT_GLARE_ON_SECONDS = 2.0
DEFAULT_GLARE_OFF_SECONDS = 1.0
DEFAULT_MQTT_HOST = "localhost"
DEFAULT_MQTT_PORT = 1883
DEFAULT_MQTT_CLIENT_ID = "lightsentinel"
DEFAULT_TOPIC_PREFIX = "lightsentinel"
DEFAULT_MQTT_TOPIC = f"{DEFAULT_TOPIC_PREFIX}/glare"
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
RANGE_GLARE_TIME = (0.0, 3600.0)
RANGE_NIGHT_PADDING = (0, 1440)
RANGE_MQTT_PORT = (1, 65535)
RANGE_MQTT_QOS = (0, 2)


@dataclass(frozen=True)
class CameraConfig:
    camera_id: str
    name: str
    rtsp_url: str
    rtsp_transport: Transport = DEFAULT_RTSP_TRANSPORT
    sample_fps: float = DEFAULT_SAMPLE_FPS
    frame_width: int = DEFAULT_FRAME_WIDTH
    frame_height: int = DEFAULT_FRAME_HEIGHT
    warmup_seconds: float = DEFAULT_WARMUP_SECONDS
    stall_timeout_seconds: float = DEFAULT_STALL_TIMEOUT_SECONDS
    glare_pixel_threshold: int = DEFAULT_GLARE_PIXEL_THRESHOLD
    glare_blob_ratio_threshold: float = DEFAULT_GLARE_BLOB_RATIO_THRESHOLD
    glare_max_color_ratio: float = DEFAULT_GLARE_MAX_COLOR_RATIO
    glare_on_seconds: float = DEFAULT_GLARE_ON_SECONDS
    glare_off_seconds: float = DEFAULT_GLARE_OFF_SECONDS
    mqtt_topic: str = DEFAULT_MQTT_TOPIC
    mqtt_qos: MqttQos = DEFAULT_MQTT_QOS
    mqtt_retain: bool = DEFAULT_MQTT_RETAIN
    mqtt_payload_format: PayloadFormat = DEFAULT_MQTT_PAYLOAD_FORMAT
    mqtt_client_id: str = DEFAULT_MQTT_CLIENT_ID

    def redacted_summary(self) -> dict[str, Any]:
        """Camera settings safe for logs: no URL credentials."""
        return {
            "id": self.camera_id,
            "name": self.name,
            "rtsp_url": redact_rtsp_url(self.rtsp_url),
            "rtsp_transport": self.rtsp_transport,
            "sample_fps": self.sample_fps,
            "frame_width": self.frame_width,
            "frame_height": self.frame_height,
            "warmup_seconds": self.warmup_seconds,
            "stall_timeout_seconds": self.stall_timeout_seconds,
            "glare_pixel_threshold": self.glare_pixel_threshold,
            "glare_blob_ratio_threshold": self.glare_blob_ratio_threshold,
            "glare_max_color_ratio": self.glare_max_color_ratio,
            "glare_on_seconds": self.glare_on_seconds,
            "glare_off_seconds": self.glare_off_seconds,
            "mqtt_topic": self.mqtt_topic,
            "mqtt_qos": self.mqtt_qos,
            "mqtt_retain": self.mqtt_retain,
            "mqtt_payload_format": self.mqtt_payload_format,
            "mqtt_client_id": self.mqtt_client_id,
        }


@dataclass(frozen=True)
class Config:
    # Shared settings.
    cameras: tuple[CameraConfig, ...]
    log_level: LogLevel = DEFAULT_LOG_LEVEL
    timezone: str = DEFAULT_TIMEZONE
    location_lat: float | None = None
    location_lon: float | None = None
    night_start: str = DEFAULT_NIGHT_START
    night_end: str = DEFAULT_NIGHT_END
    night_padding_minutes: int = DEFAULT_NIGHT_PADDING_MINUTES
    night_enabled: bool = True
    mqtt_host: str = DEFAULT_MQTT_HOST
    mqtt_port: int = DEFAULT_MQTT_PORT
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_tls: bool = False
    mqtt_ca_cert: str | None = None
    mqtt_tls_insecure: bool = False
    ha_discovery_enabled: bool = False
    ha_discovery_prefix: str = DEFAULT_HA_PREFIX

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def use_sun_schedule(self) -> bool:
        return self.location_lat is not None and self.location_lon is not None

    def redacted_summary(self) -> dict[str, Any]:
        """Configuration safe for logs: no URL credentials, no passwords."""
        return {
            "cameras": [camera.redacted_summary() for camera in self.cameras],
            "log_level": self.log_level,
            "timezone": self.timezone,
            "location_lat": self.location_lat,
            "location_lon": self.location_lon,
            "night_start": self.night_start,
            "night_end": self.night_end,
            "night_padding_minutes": self.night_padding_minutes,
            "night_enabled": self.night_enabled,
            "mqtt_host": self.mqtt_host,
            "mqtt_port": self.mqtt_port,
            "mqtt_username": self.mqtt_username,
            "mqtt_password": "***" if self.mqtt_password else None,
            "mqtt_tls": self.mqtt_tls,
            "mqtt_ca_cert": self.mqtt_ca_cert,
            "mqtt_tls_insecure": self.mqtt_tls_insecure,
            "ha_discovery_enabled": self.ha_discovery_enabled,
            "ha_discovery_prefix": self.ha_discovery_prefix,
        }


@dataclass(frozen=True)
class _CameraDefaults:
    rtsp_transport: Transport
    sample_fps: float
    frame_width: int
    frame_height: int
    warmup_seconds: float
    stall_timeout_seconds: float
    glare_pixel_threshold: int
    glare_blob_ratio_threshold: float
    glare_max_color_ratio: float
    glare_on_seconds: float
    glare_off_seconds: float
    mqtt_qos: MqttQos
    mqtt_retain: bool
    mqtt_payload_format: PayloadFormat


@dataclass(frozen=True)
class _SharedSettings:
    log_level: LogLevel
    timezone: str
    location_lat: float | None
    location_lon: float | None
    night_start: str
    night_end: str
    night_padding_minutes: int
    night_enabled: bool
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str | None
    mqtt_password: str | None
    mqtt_tls: bool
    mqtt_ca_cert: str | None
    mqtt_tls_insecure: bool
    ha_discovery_enabled: bool
    ha_discovery_prefix: str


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


def _validate_rtsp_url(url: str, env_name: str) -> str:
    if any(ch.isspace() for ch in url):
        raise ConfigError(f"{env_name} is invalid: contains whitespace")

    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        raise ConfigError(f"{env_name} is invalid") from None

    if parsed.scheme.lower() not in {"rtsp", "rtsps"} or not parsed.netloc:
        raise ConfigError(f"{env_name} must be a valid rtsp:// or rtsps:// URL")
    return url


def _parse_topic(
    environ: Mapping[str, str], name: str, default: str
) -> str:
    topic = _env_str(environ, name, default)
    if any(ch in topic for ch in _MQTT_WILDCARDS):
        raise ConfigError(f"{name} must not contain wildcards or null")
    return topic


def _check_stall_timeout(
    env_name: str, fps_name: str, stall_timeout: float, sample_fps: float
) -> None:
    frame_interval = 1.0 / sample_fps
    if stall_timeout <= frame_interval:
        raise ConfigError(
            f"{env_name} must exceed the frame interval "
            f"(1 / {fps_name} = {frame_interval:.2f}s)"
        )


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


def _discovery_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or DEFAULT_CAMERA_NAME


def _default_client_id(identifier: str) -> str:
    host = _slugify(socket.gethostname())[:_CLIENT_ID_PART_MAX]
    cam = _slugify(identifier)[:_CLIENT_ID_PART_MAX]
    return f"{DEFAULT_MQTT_CLIENT_ID}-{cam}-{host}-{os.getpid()}"


def _parse_hhmm_env(environ: Mapping[str, str], name: str, default: str) -> str:
    raw = _env_str(environ, name, default)
    try:
        parsed = parse_hhmm(raw)
    except NightScheduleError:
        raise ConfigError(f"{name} must be a time in HH:MM (00:00-23:59)") from None
    return f"{parsed.hour:02d}:{parsed.minute:02d}"


def _load_location(
    environ: Mapping[str, str],
) -> tuple[float | None, float | None]:
    lat_raw = _raw(environ, ENV_LOCATION_LAT)
    lon_raw = _raw(environ, ENV_LOCATION_LON)
    if (lat_raw is None) != (lon_raw is None):
        raise ConfigError(
            f"{ENV_LOCATION_LAT} and {ENV_LOCATION_LON} must be set together"
        )
    if lat_raw is None or lon_raw is None:
        return None, None

    try:
        lat, lon = float(lat_raw), float(lon_raw)
    except ValueError:
        raise ConfigError(
            f"{ENV_LOCATION_LAT} and {ENV_LOCATION_LON} must be decimal numbers"
        ) from None

    if not math.isfinite(lat) or not (-90.0 <= lat <= 90.0):
        raise ConfigError(f"{ENV_LOCATION_LAT} must be between -90 and 90")
    if not math.isfinite(lon) or not (-180.0 <= lon <= 180.0):
        raise ConfigError(f"{ENV_LOCATION_LON} must be between -180 and 180")
    return lat, lon


def _load_shared(env: Mapping[str, str]) -> _SharedSettings:
    timezone = _resolve_timezone(env)
    lat, lon = _load_location(env)
    night_start = _parse_hhmm_env(env, ENV_NIGHT_START, DEFAULT_NIGHT_START)
    night_end = _parse_hhmm_env(env, ENV_NIGHT_END, DEFAULT_NIGHT_END)
    if night_start == night_end:
        raise ConfigError(f"{ENV_NIGHT_START} and {ENV_NIGHT_END} must differ")
    padding = _env_int(
        env, ENV_NIGHT_PADDING, DEFAULT_NIGHT_PADDING_MINUTES, *RANGE_NIGHT_PADDING
    )
    night_enabled = _env_flag(env, ENV_NIGHT_ENABLED, _FlagDefault.ON)

    # MQTT connection and Home Assistant discovery are shared.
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

    ha_enabled = _env_flag(env, ENV_HA_ENABLED)
    ha_prefix = _env_str(env, ENV_HA_PREFIX, DEFAULT_HA_PREFIX).rstrip("/")
    if ha_enabled and (
        not ha_prefix or any(ch in ha_prefix for ch in _MQTT_WILDCARDS)
    ):
        raise ConfigError(f"{ENV_HA_PREFIX} is invalid")

    return _SharedSettings(
        log_level=_env_enum(env, ENV_LOG_LEVEL, LogLevel, DEFAULT_LOG_LEVEL),
        timezone=timezone,
        location_lat=lat,
        location_lon=lon,
        night_start=night_start,
        night_end=night_end,
        night_padding_minutes=padding,
        night_enabled=night_enabled,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        mqtt_username=mqtt_username,
        mqtt_password=mqtt_password,
        mqtt_tls=mqtt_tls,
        mqtt_ca_cert=mqtt_ca_cert,
        mqtt_tls_insecure=mqtt_tls_insecure,
        ha_discovery_enabled=ha_enabled,
        ha_discovery_prefix=ha_prefix,
    )


def _load_camera_defaults(env: Mapping[str, str]) -> _CameraDefaults:
    sample_fps = _env_float(env, ENV_SAMPLE_FPS, DEFAULT_SAMPLE_FPS, *RANGE_SAMPLE_FPS)
    stall_timeout = _env_float(
        env, ENV_STALL_TIMEOUT, DEFAULT_STALL_TIMEOUT_SECONDS, *RANGE_STALL_TIMEOUT
    )
    _check_stall_timeout(ENV_STALL_TIMEOUT, ENV_SAMPLE_FPS, stall_timeout, sample_fps)

    return _CameraDefaults(
        rtsp_transport=_env_enum(
            env, ENV_RTSP_TRANSPORT, Transport, DEFAULT_RTSP_TRANSPORT
        ),
        sample_fps=sample_fps,
        frame_width=_env_int(
            env, ENV_FRAME_WIDTH, DEFAULT_FRAME_WIDTH, *RANGE_FRAME_WIDTH
        ),
        frame_height=_env_int(
            env, ENV_FRAME_HEIGHT, DEFAULT_FRAME_HEIGHT, *RANGE_FRAME_HEIGHT
        ),
        warmup_seconds=_env_float(
            env, ENV_WARMUP_SECONDS, DEFAULT_WARMUP_SECONDS, *RANGE_WARMUP_SECONDS
        ),
        stall_timeout_seconds=stall_timeout,
        glare_pixel_threshold=_env_int(
            env, ENV_GLARE_PIXEL, DEFAULT_GLARE_PIXEL_THRESHOLD, *RANGE_GLARE_PIXEL
        ),
        glare_blob_ratio_threshold=_env_float(
            env,
            ENV_GLARE_BLOB,
            DEFAULT_GLARE_BLOB_RATIO_THRESHOLD,
            *RANGE_GLARE_RATIO,
        ),
        glare_max_color_ratio=_env_float(
            env,
            ENV_GLARE_MAX_COLOR,
            DEFAULT_GLARE_MAX_COLOR_RATIO,
            *RANGE_GLARE_RATIO,
        ),
        glare_on_seconds=_env_float(
            env, ENV_GLARE_ON, DEFAULT_GLARE_ON_SECONDS, *RANGE_GLARE_TIME
        ),
        glare_off_seconds=_env_float(
            env, ENV_GLARE_OFF, DEFAULT_GLARE_OFF_SECONDS, *RANGE_GLARE_TIME
        ),
        mqtt_qos=_env_enum(env, ENV_MQTT_QOS, MqttQos, DEFAULT_MQTT_QOS),
        mqtt_retain=_env_flag(env, ENV_MQTT_RETAIN),
        mqtt_payload_format=_env_enum(
            env, ENV_MQTT_FORMAT, PayloadFormat, DEFAULT_MQTT_PAYLOAD_FORMAT
        ),
    )


def _legacy_camera(
    env: Mapping[str, str],
    url: str,
    defaults: _CameraDefaults,
    explicit_client_id: str | None,
) -> CameraConfig:
    name = _env_str(env, ENV_CAMERA_NAME, DEFAULT_CAMERA_NAME)
    topic = _parse_topic(env, ENV_MQTT_TOPIC, DEFAULT_MQTT_TOPIC)
    client_id = explicit_client_id or _default_client_id(name)
    return CameraConfig(
        camera_id=name,
        name=name,
        rtsp_url=_validate_rtsp_url(url, ENV_RTSP_URL),
        rtsp_transport=defaults.rtsp_transport,
        sample_fps=defaults.sample_fps,
        frame_width=defaults.frame_width,
        frame_height=defaults.frame_height,
        warmup_seconds=defaults.warmup_seconds,
        stall_timeout_seconds=defaults.stall_timeout_seconds,
        glare_pixel_threshold=defaults.glare_pixel_threshold,
        glare_blob_ratio_threshold=defaults.glare_blob_ratio_threshold,
        glare_max_color_ratio=defaults.glare_max_color_ratio,
        glare_on_seconds=defaults.glare_on_seconds,
        glare_off_seconds=defaults.glare_off_seconds,
        mqtt_topic=topic,
        mqtt_qos=defaults.mqtt_qos,
        mqtt_retain=defaults.mqtt_retain,
        mqtt_payload_format=defaults.mqtt_payload_format,
        mqtt_client_id=client_id,
    )


def _named_camera(
    camera_id: str,
    fields: Mapping[str, str],
    defaults: _CameraDefaults,
    explicit_client_id: str | None,
) -> CameraConfig:
    prefix = f"{PREFIX}CAMERA_{camera_id}_"
    unknown = sorted(field for field in fields if field not in _CAMERA_FIELDS)
    if unknown:
        raise ConfigError(f"{prefix}{unknown[0]} is not a supported camera setting")

    cam_env = {prefix + field: value for field, value in fields.items()}

    def name(field: str) -> str:
        return prefix + field

    url = _raw(cam_env, name("RTSP_URL"))
    if url is None:
        raise ConfigError(f"{name('RTSP_URL')} is required")
    url = _validate_rtsp_url(url, name("RTSP_URL"))

    sample_fps = _env_float(
        cam_env, name("SAMPLE_FPS"), defaults.sample_fps, *RANGE_SAMPLE_FPS
    )
    stall_timeout = _env_float(
        cam_env,
        name("RTSP_STALL_TIMEOUT_SECONDS"),
        defaults.stall_timeout_seconds,
        *RANGE_STALL_TIMEOUT,
    )
    _check_stall_timeout(
        name("RTSP_STALL_TIMEOUT_SECONDS"),
        name("SAMPLE_FPS"),
        stall_timeout,
        sample_fps,
    )

    topic_default = f"{DEFAULT_TOPIC_PREFIX}/{camera_id.lower()}/glare"
    client_id = (
        f"{explicit_client_id}-{camera_id.lower()}"
        if explicit_client_id is not None
        else _default_client_id(camera_id)
    )
    return CameraConfig(
        camera_id=camera_id,
        name=_env_str(cam_env, name("NAME"), camera_id),
        rtsp_url=url,
        rtsp_transport=_env_enum(
            cam_env, name("RTSP_TRANSPORT"), Transport, defaults.rtsp_transport
        ),
        sample_fps=sample_fps,
        frame_width=_env_int(
            cam_env, name("FRAME_WIDTH"), defaults.frame_width, *RANGE_FRAME_WIDTH
        ),
        frame_height=_env_int(
            cam_env, name("FRAME_HEIGHT"), defaults.frame_height, *RANGE_FRAME_HEIGHT
        ),
        warmup_seconds=_env_float(
            cam_env,
            name("WARMUP_SECONDS"),
            defaults.warmup_seconds,
            *RANGE_WARMUP_SECONDS,
        ),
        stall_timeout_seconds=stall_timeout,
        glare_pixel_threshold=_env_int(
            cam_env,
            name("GLARE_PIXEL_THRESHOLD"),
            defaults.glare_pixel_threshold,
            *RANGE_GLARE_PIXEL,
        ),
        glare_blob_ratio_threshold=_env_float(
            cam_env,
            name("GLARE_BLOB_RATIO_THRESHOLD"),
            defaults.glare_blob_ratio_threshold,
            *RANGE_GLARE_RATIO,
        ),
        glare_max_color_ratio=_env_float(
            cam_env,
            name("GLARE_MAX_COLOR_RATIO"),
            defaults.glare_max_color_ratio,
            *RANGE_GLARE_RATIO,
        ),
        glare_on_seconds=_env_float(
            cam_env,
            name("GLARE_ON_SECONDS"),
            defaults.glare_on_seconds,
            *RANGE_GLARE_TIME,
        ),
        glare_off_seconds=_env_float(
            cam_env,
            name("GLARE_OFF_SECONDS"),
            defaults.glare_off_seconds,
            *RANGE_GLARE_TIME,
        ),
        mqtt_topic=_parse_topic(cam_env, name("MQTT_TOPIC"), topic_default),
        mqtt_qos=_env_enum(cam_env, name("MQTT_QOS"), MqttQos, defaults.mqtt_qos),
        mqtt_retain=_env_flag(cam_env, name("MQTT_RETAIN")),
        mqtt_payload_format=_env_enum(
            cam_env,
            name("MQTT_PAYLOAD_FORMAT"),
            PayloadFormat,
            defaults.mqtt_payload_format,
        ),
        mqtt_client_id=client_id,
    )


def _camera_groups(env: Mapping[str, str]) -> dict[str, dict[str, str]]:
    groups: dict[str, dict[str, str]] = {}
    for key, value in env.items():
        match = _CAMERA_ENV_RE.match(key)
        if match is None:
            continue
        camera_id, field = match.groups()
        groups.setdefault(camera_id, {})[field] = value
    return groups


def _check_collisions(cameras: list[CameraConfig]) -> None:
    topics: set[str] = set()
    ids: set[str] = set()
    for camera in cameras:
        if camera.mqtt_topic in topics:
            raise ConfigError(f"duplicate MQTT topic {camera.mqtt_topic!r}")
        topics.add(camera.mqtt_topic)

        slug = _discovery_slug(camera.camera_id)
        if slug in ids:
            raise ConfigError(f"duplicate camera id {camera.camera_id!r}")
        ids.add(slug)


def _load_cameras(
    env: Mapping[str, str], defaults: _CameraDefaults
) -> list[CameraConfig]:
    explicit_client_id = _raw(env, ENV_MQTT_CLIENT_ID)
    legacy_url = _raw(env, ENV_RTSP_URL)
    groups = _camera_groups(env)

    if legacy_url is None and _raw(env, ENV_MQTT_TOPIC) is not None:
        raise ConfigError(
            f"{ENV_MQTT_TOPIC} requires {ENV_RTSP_URL}; "
            f"use {PREFIX}CAMERA_<ID>_MQTT_TOPIC for named cameras"
        )

    cameras: list[CameraConfig] = []
    if legacy_url is not None:
        cameras.append(_legacy_camera(env, legacy_url, defaults, explicit_client_id))

    for camera_id in sorted(groups, key=str.lower):
        cameras.append(
            _named_camera(camera_id, groups[camera_id], defaults, explicit_client_id)
        )

    if not cameras:
        raise ConfigError(
            f"{ENV_RTSP_URL} or {PREFIX}CAMERA_<ID>_RTSP_URL is required"
        )

    _check_collisions(cameras)
    return cameras


def load_config(environ: Mapping[str, str] | None = None) -> Config:
    """Build configuration from environment variables, applying defaults."""
    env: Mapping[str, str] = os.environ if environ is None else environ
    shared = _load_shared(env)
    defaults = _load_camera_defaults(env)
    cameras = _load_cameras(env, defaults)

    return Config(
        cameras=tuple(cameras),
        log_level=shared.log_level,
        timezone=shared.timezone,
        location_lat=shared.location_lat,
        location_lon=shared.location_lon,
        night_start=shared.night_start,
        night_end=shared.night_end,
        night_padding_minutes=shared.night_padding_minutes,
        night_enabled=shared.night_enabled,
        mqtt_host=shared.mqtt_host,
        mqtt_port=shared.mqtt_port,
        mqtt_username=shared.mqtt_username,
        mqtt_password=shared.mqtt_password,
        mqtt_tls=shared.mqtt_tls,
        mqtt_ca_cert=shared.mqtt_ca_cert,
        mqtt_tls_insecure=shared.mqtt_tls_insecure,
        ha_discovery_enabled=shared.ha_discovery_enabled,
        ha_discovery_prefix=shared.ha_discovery_prefix,
    )
