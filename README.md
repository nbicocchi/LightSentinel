# LightSentinel

## Why

Frigate detects objects, not glare. A bright light aimed at the camera can
white it out without any recognizable object, so Frigate reports nothing.

LightSentinel analyzes a low-rate grayscale RTSP substream during the night
window (or 24/7 when `LS_NIGHT_ENABLED=false`), finds the largest connected
blob of saturated pixels, and publishes MQTT events when glare starts and
clears.

## Run

Create `.env` in the project directory (ignored by git and Docker):

```bash
LS_CAMERA_FRONT_RTSP_URL='rtsp://user:password@camera.local:554/substream'
LS_CAMERA_FRONT_NAME='Front door'
LS_MQTT_HOST='127.0.0.1'
LS_MQTT_PORT='1883'
LS_TIMEZONE='Europe/Rome'
LS_LOCATION_LAT='45.07'
LS_LOCATION_LON='7.69'
LS_HA_DISCOVERY_ENABLED='true'
```

Start:

```bash
docker compose up -d --build
```

Compose uses host networking, so `127.0.0.1` reaches a broker on the host.
Restart after `.env` changes with `docker compose up -d`.

Add more cameras with more `LS_CAMERA_<ID>_*` blocks (ID: letters/digits).
Legacy single-camera `LS_RTSP_URL` also works, alone or with named cameras.

## Configuration

All variables are read at startup. Empty value = default, except
`LS_CAMERA_<ID>_RTSP_URL`.

### Shared

| Variable | Default | Meaning |
|---|---|---|
| `LS_RTSP_URL` | – | Legacy single-camera RTSP URL |
| `LS_TIMEZONE` | `TZ` or `UTC` | IANA timezone, e.g. `Europe/Rome` |
| `LS_LOCATION_LAT` / `LS_LOCATION_LON` | – | Coordinates: night from sunset/sunrise |
| `LS_NIGHT_START` / `LS_NIGHT_END` | `20:00` / `06:00` | Fixed night window |
| `LS_NIGHT_PADDING_MIN` | `0` | Minutes added before/after night |
| `LS_NIGHT_ENABLED` | `true` | `false` = analyze 24/7, padding ignored |
| `LS_HA_DISCOVERY_ENABLED` | `false` | Home Assistant MQTT discovery |
| `LS_HA_DISCOVERY_PREFIX` | `homeassistant` | HA discovery prefix |
| `LS_LOG_LEVEL` | `INFO` | `DEBUG` also logs per-frame metrics |
| `LS_MQTT_HOST` / `LS_MQTT_PORT` | `localhost` / `1883` | Broker address |
| `LS_MQTT_USERNAME` / `LS_MQTT_PASSWORD` | – | Broker credentials |
| `LS_MQTT_TLS` / `LS_MQTT_CA_CERT` / `LS_MQTT_TLS_INSECURE` | `false` / – / `false` | TLS options |
| `LS_MQTT_CLIENT_ID` | generated | Base client id; named cameras append `-<id>` |

### Per camera

Use unprefixed variables as defaults for all cameras, or override per camera
with `LS_CAMERA_<ID>_<VARIABLE>` (e.g. `LS_CAMERA_FRONT_SAMPLE_FPS=2`).
`LS_CAMERA_<ID>_RTSP_URL` is required per named camera.

| Variable | Default | Meaning |
|---|---|---|
| `LS_RTSP_URL` | – | RTSP stream (`rtsp://` or `rtsps://`) |
| `LS_CAMERA_NAME` / `LS_CAMERA_<ID>_NAME` | `camera` / `<ID>` | Display name |
| `LS_RTSP_TRANSPORT` | `tcp` | `tcp` or `udp` |
| `LS_SAMPLE_FPS` | `1` | Analyzed frames per second (0.1–10) |
| `LS_FRAME_WIDTH` / `LS_FRAME_HEIGHT` | `160` / `90` | Grayscale frame size |
| `LS_WARMUP_SECONDS` | `8` | Seconds ignored after first frame |
| `LS_RTSP_STALL_TIMEOUT_SECONDS` | `15` | No-frame timeout before ffmpeg restart |
| `LS_GLARE_PIXEL_THRESHOLD` | `235` | Saturated pixel luma (0–255) |
| `LS_GLARE_BLOB_RATIO_THRESHOLD` | `0.01` | Largest saturated blob / frame pixels (0–1) |
| `LS_GLARE_MAX_COLOR_RATIO` | `0.02` | Max chromatic pixel fraction; color day frames are ignored |
| `LS_GLARE_ON_SECONDS` | `2` | Persistence before `ON` |
| `LS_GLARE_OFF_SECONDS` | `1` | Seconds ON before automatic `OFF`; re-arms when blob clears |
| `LS_MQTT_TOPIC` | `lightsentinel/glare` / `lightsentinel/<id>/glare` | Event topic |
| `LS_MQTT_QOS` | `1` | QoS 0, 1 or 2 |
| `LS_MQTT_RETAIN` | `false` | Retained events |
| `LS_MQTT_PAYLOAD_FORMAT` | `json` | `json` or `text` (`ON`/`OFF`) |

Glare triggers when the largest 4-connected blob of pixels with luma >=
`LS_GLARE_PIXEL_THRESHOLD` covers at least `LS_GLARE_BLOB_RATIO_THRESHOLD`
of the frame AND chromatic pixels are below `LS_GLARE_MAX_COLOR_RATIO`.
Color frames (camera day mode) are ignored, so daylight causes no events.
`ON` then auto-resets to `OFF` after `LS_GLARE_OFF_SECONDS`; the detector
re-arms only after the blob clears.

JSON payload example:

```json
{"camera":"Front door","event":"glare_detected","state":"ON","timestamp":"2026-01-15T01:02:03.456Z","metrics":{"blob_ratio":0.0295,"color_ratio":0.0},"thresholds":{"blob_ratio":0.01,"max_color_ratio":0.02,"pixel_luma":235}}
```

`glare_cleared` (`state: OFF`) is published on recovery.

With `LS_HA_DISCOVERY_ENABLED=true`, discovery creates a device
`LightSentinel <name>` with binary sensor `Glare` (`device_class: tamper`,
accepted by Alarmo).
