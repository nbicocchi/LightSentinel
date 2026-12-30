# LightSentinel

## Why

Frigate detects objects, not glare. A bright light aimed at the camera can
white it out without any recognizable object, so Frigate reports nothing.

LightSentinel analyzes a low-rate grayscale RTSP substream, sums the areas of
all connected blobs of saturated pixels, and publishes MQTT events when their
total area jumps.

## Run

Copy the tracked example and fill in real values:

```bash
cp .env.example .env
```

`.env` is ignored by git and Docker. Example content:

```bash
LS_RTSP_URL='rtsp://user:password@camera.local:554/substream'
LS_CAMERA_NAME='Annke'
LS_MQTT_TOPIC='lightsentinel/front/glare'
LS_MQTT_HOST='broker.local'
LS_MQTT_PORT='1883'
LS_TIMEZONE='Europe/Rome'
LS_NIGHT_ENABLED='true'
LS_NIGHT_START='00:00'
LS_NIGHT_END='06:00'
LS_HA_DISCOVERY_ENABLED='true'
```

Start:

```bash
docker compose up -d --build
```

`LS_MQTT_HOST` options:
- broker on host: host LAN IP (not `localhost`)
- broker container on a shared Docker network: its service/container name; attach with local `docker-compose.override.yml` (ignored by git/Docker):

```yaml
services:
  lightsentinel:
    networks: [mqtt-net]
networks:
  mqtt-net:
    external: true
```

Restart after `.env` changes with `docker compose up -d`.

## Configuration

All variables are read at startup. Empty value = default, except
`LS_RTSP_URL` (required).

### Shared

| Variable | Default | Meaning |
|---|---|---|
| `LS_RTSP_URL` | – | RTSP stream (`rtsp://` or `rtsps://`) |
| `LS_CAMERA_NAME` | `camera` | Display name in logs, payload, HA |
| `LS_TIMEZONE` | `TZ` or `UTC` | IANA timezone for night hours |
| `LS_NIGHT_ENABLED` | `true` | `false` = analyze 24/7 |
| `LS_NIGHT_START` / `LS_NIGHT_END` | `20:00` / `06:00` | Explicit local night hours |
| `LS_HA_DISCOVERY_ENABLED` | `false` | Home Assistant MQTT discovery |
| `LS_HA_DISCOVERY_PREFIX` | `homeassistant` | HA discovery prefix |
| `LS_LOG_LEVEL` | `INFO` | `DEBUG` logs per-frame metrics |
| `LS_MQTT_HOST` / `LS_MQTT_PORT` | `localhost` / `1883` | Broker address |
| `LS_MQTT_USERNAME` / `LS_MQTT_PASSWORD` | – | Broker credentials |
| `LS_MQTT_TLS` / `LS_MQTT_CA_CERT` / `LS_MQTT_TLS_INSECURE` | `false` / – / `false` | TLS options |
| `LS_MQTT_CLIENT_ID` | generated | Default `lightsentinel-<camera>-<host>-<pid>` |

Night window crosses midnight when end <= start. Start inclusive, end exclusive.
Compose maps `LS_TIMEZONE` to container `TZ` for log timestamps.

Notes: `LS_MQTT_PASSWORD` requires `LS_MQTT_USERNAME`; `LS_MQTT_TLS_INSECURE`
requires `LS_MQTT_TLS=true`; `LS_RTSP_STALL_TIMEOUT_SECONDS` must exceed
`1 / LS_SAMPLE_FPS`.

### Stream and detection

| Variable | Default | Meaning |
|---|---|---|
| `LS_RTSP_TRANSPORT` | `tcp` | `tcp` or `udp` |
| `LS_SAMPLE_FPS` | `1` | Analyzed frames per second (0.1–10) |
| `LS_FRAME_WIDTH` / `LS_FRAME_HEIGHT` | `160` / `90` | Grayscale frame size |
| `LS_WARMUP_SECONDS` | `8` | Seconds ignored after first frame |
| `LS_RTSP_STALL_TIMEOUT_SECONDS` | `15` | No-frame timeout before ffmpeg restart |
| `LS_GLARE_PIXEL_THRESHOLD` | `180` | Saturated pixel luma (0–255) |
| `LS_GLARE_RISE_THRESHOLD` | `0.001` | Minimum total blob area rise over previous frame (0–1) |
| `LS_GLARE_COOLDOWN_SECONDS` | `60` | Silence after ON before another ON (0–86400) |
| `LS_MQTT_TOPIC` | `lightsentinel/glare` | Event topic |
| `LS_MQTT_QOS` | `1` | QoS 0, 1 or 2 |
| `LS_MQTT_RETAIN` | `false` | Retained events |
| `LS_MQTT_PAYLOAD_FORMAT` | `json` | `json` or `text` (`ON`/`OFF`) |

`blob_ratio` = pixels in all 4-connected blobs with luma >=
`LS_GLARE_PIXEL_THRESHOLD`, divided by total pixels. First frame after
start/reset is only the baseline. Glare triggers when `blob_ratio` rises by at
least `LS_GLARE_RISE_THRESHOLD` versus the previous frame: `ON` on that frame,
`OFF` on the next, then no new `ON` during cooldown.

JSON payload example:

```json
{"camera":"Annke","event":"glare_detected","state":"ON","timestamp":"2026-01-15T01:02:03.456Z","metrics":{"blob_ratio":0.0295},"thresholds":{"cooldown_seconds":60.0,"pixel_luma":235,"rise":0.005}}
```

With `LS_HA_DISCOVERY_ENABLED=true`, discovery creates a device
`LightSentinel <name>` with binary sensor `Glare` (`device_class: tamper`,
accepted by Alarmo).
