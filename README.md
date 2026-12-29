# LightSentinel

Lightweight Docker container: reads one or more RTSP streams, analyzes frames **at night only**, and publishes **MQTT** messages when a camera is glared (and when glare clears).

Built for cases where Frigate detects nothing: glare is detected from mean luma and saturated-pixel ratio, with temporal hysteresis to ignore passing lights.

## How it works

```
RTSP camera ─▶ ffmpeg ─▶ gray frames ─▶ GlareDetector ─▶ MqttPublisher ─▶ MQTT broker
                 ▲                           ▲                               │
           StreamSettings              NightSchedule                Home Assistant / clients
```

1. **Night window** – Sunset/sunrise (with `LS_LOCATION_LAT` and `LS_LOCATION_LON`) or fixed hours (`LS_NIGHT_START`/`LS_NIGHT_END`), extended by `LS_NIGHT_PADDING_MIN`. Outside the window ffmpeg is not started.
2. **Capture** – At night ffmpeg reads the RTSP stream (substream recommended), keeps `LS_SAMPLE_FPS` frames per second, scales to `LS_FRAME_WIDTH`x`LS_FRAME_HEIGHT` grayscale, and pipes frames to the app. Crashed or stalled ffmpeg is restarted automatically.
3. **Detection** – Per frame:
   - `mean_luma`: mean luma (0–255)
   - `bright_ratio`: fraction of pixels with luma >= `LS_GLARE_PIXEL_THRESHOLD`

   Frame is a glare candidate if `mean_luma >= LS_GLARE_MEAN_THRESHOLD` **or** `bright_ratio >= LS_GLARE_BRIGHT_RATIO_THRESHOLD`.
   - `glare_detected` (`state: ON`) after the condition persists for `LS_GLARE_ON_SECONDS`
   - `glare_cleared` (`state: OFF`) after normal condition persists for `LS_GLARE_OFF_SECONDS`
   - First `LS_WARMUP_SECONDS` after the first frame are ignored; state resets on stream restart.
4. **MQTT** – Published on ON/OFF transitions only. Last event is queued while the broker is unreachable and sent on reconnect. Optional Home Assistant discovery.

## Security and configuration

- All settings are `LS_*` environment variables overriding internal defaults. Empty value means unset (default used), except `LS_RTSP_URL` which is required.
- Pass the RTSP URL (including credentials) via environment only (`-e`, `--env-file`, or Compose `.env`). It is never baked into the image or repo.
- RTSP URL credentials and MQTT password are masked in logs.
- `.env` and `.env.*` are excluded by `.gitignore` and `.dockerignore`.

### Stream and analysis

Unprefixed values below are defaults for every camera; each can be overridden per camera with `LS_CAMERA_<ID>_<NAME>` (see Multiple cameras).

| Variable | Default | Description |
|---|---|---|
| `LS_RTSP_URL` | *(required)* | `rtsp://` or `rtsps://` URL; `user:password@host` allowed. |
| `LS_RTSP_TRANSPORT` | `tcp` | RTSP transport: `tcp` or `udp`. |
| `LS_SAMPLE_FPS` | `1` | Analyzed frames per second (0.1–10). |
| `LS_FRAME_WIDTH` | `160` | Analyzed frame width in pixels (16–1920). |
| `LS_FRAME_HEIGHT` | `90` | Analyzed frame height in pixels (16–1080). |
| `LS_WARMUP_SECONDS` | `8` | Seconds ignored after first frame (0–600). |
| `LS_RTSP_STALL_TIMEOUT_SECONDS` | `15` | No frame for this time restarts ffmpeg (2–3600, must exceed `1/LS_SAMPLE_FPS`). |
| `LS_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `LS_CAMERA_NAME` | `camera` | Name used in MQTT payload and Home Assistant discovery. |

### Night window

| Variable | Default | Description |
|---|---|---|
| `LS_TIMEZONE` | `TZ` if set, else `UTC` | IANA timezone, e.g. `Europe/Rome`. |
| `LS_LOCATION_LAT` | – | Latitude (-90..90). With longitude, night comes from sunset/sunrise. |
| `LS_LOCATION_LON` | – | Longitude (-180..180). |
| `LS_NIGHT_START` | `20:00` | Fixed window start `HH:MM` (used without coordinates or for polar fallback). |
| `LS_NIGHT_END` | `06:00` | Fixed window end `HH:MM`; crossing midnight if before start. |
| `LS_NIGHT_PADDING_MIN` | `30` | Minutes added before start and after end (0–1440). |

With coordinates: night of day D spans `sunset(D) - padding` to `sunrise(D+1) + padding`. Polar days without sunrise/sunset fall back to the fixed window. Start is inclusive, end exclusive.

### Glare detection

| Variable | Default | Description |
|---|---|---|
| `LS_GLARE_MEAN_THRESHOLD` | `85` | Mean luma threshold (0–256). Higher = less sensitive. |
| `LS_GLARE_PIXEL_THRESHOLD` | `235` | Minimum luma (0–255) for a bright/saturated pixel. |
| `LS_GLARE_BRIGHT_RATIO_THRESHOLD` | `0.03` | Minimum bright-pixel fraction for glare candidate (0–1). |
| `LS_GLARE_ON_SECONDS` | `2` | Persistence needed to emit `ON` (0 = immediate). |
| `LS_GLARE_OFF_SECONDS` | `5` | Persistence needed to emit `OFF` (0 = immediate). |

### MQTT

| Variable | Default | Description |
|---|---|---|
| `LS_MQTT_HOST` | `localhost` | Broker hostname/IP. |
| `LS_MQTT_PORT` | `1883` | Broker port. |
| `LS_MQTT_USERNAME` | – | MQTT username (optional). |
| `LS_MQTT_PASSWORD` | – | MQTT password (requires username). |
| `LS_MQTT_TLS` | `false` | Enable TLS. |
| `LS_MQTT_CA_CERT` | – | CA PEM file path (optional; defaults to system CAs). |
| `LS_MQTT_TLS_INSECURE` | `false` | Skip certificate/hostname checks (requires TLS). |
| `LS_MQTT_CLIENT_ID` | generated | Default `lightsentinel-<camera>-<hostname>-<pid>`. |
| `LS_MQTT_TOPIC` | `lightsentinel/glare` | State/event topic (no `+`/`#` wildcards). |
| `LS_MQTT_QOS` | `1` | QoS 0, 1 or 2. |
| `LS_MQTT_RETAIN` | `false` | Publish messages as retained. |
| `LS_MQTT_PAYLOAD_FORMAT` | `json` | `json` (state + metrics + thresholds) or `text` (`ON`/`OFF`). |
| `LS_HA_DISCOVERY_ENABLED` | `false` | Publish Home Assistant MQTT discovery for a `binary_sensor`. |
| `LS_HA_DISCOVERY_PREFIX` | `homeassistant` | Home Assistant discovery prefix. |

### Multiple cameras

Named cameras use `LS_CAMERA_<ID>_*` variables (ID = letters/digits):

```bash
LS_CAMERA_FRONT_RTSP_URL=rtsp://user:password@camera1.local:554/substream
LS_CAMERA_FRONT_NAME="Front door"
LS_CAMERA_FRONT_GLARE_MEAN_THRESHOLD=110
LS_CAMERA_BACK_RTSP_URL=rtsp://user:password@camera2.local:554/substream
```

- `RTSP_URL` is required per camera.
- Defaults: `NAME=<ID>`, `MQTT_TOPIC=lightsentinel/<id>/glare`, client id derived from ID.
- Overridable fields: `NAME`, `RTSP_TRANSPORT`, `SAMPLE_FPS`, `FRAME_WIDTH`, `FRAME_HEIGHT`, `WARMUP_SECONDS`, `RTSP_STALL_TIMEOUT_SECONDS`, `GLARE_MEAN_THRESHOLD`, `GLARE_PIXEL_THRESHOLD`, `GLARE_BRIGHT_RATIO_THRESHOLD`, `GLARE_ON_SECONDS`, `GLARE_OFF_SECONDS`, `MQTT_TOPIC`, `MQTT_QOS`, `MQTT_RETAIN`, `MQTT_PAYLOAD_FORMAT`.
- Unprefixed stream/detection/MQTT-payload variables act as defaults for all cameras.
- Night window, MQTT connection/TLS/auth, HA discovery and log level are shared.
- Legacy `LS_RTSP_URL` works alone or alongside named cameras; its topic is `LS_MQTT_TOPIC` (default `lightsentinel/glare`). Using `LS_MQTT_TOPIC` without `LS_RTSP_URL` is rejected.
- MQTT topics must be unique. HA discovery `unique_id` is `lightsentinel_<id>_glare` for named cameras (legacy uses the camera name).
- Compose `env_file: .env` passes all `LS_CAMERA_*` variables. With `docker run`, pass them with `-e` or `--env-file`.

## MQTT payload

With `LS_MQTT_PAYLOAD_FORMAT=json` (default):

```json
{
  "camera": "camera",
  "event": "glare_detected",
  "state": "ON",
  "timestamp": "2026-01-15T01:02:03.456Z",
  "metrics": {"mean_luma": 180.13, "bright_ratio": 0.4568},
  "thresholds": {"mean_luma": 85.0, "bright_ratio": 0.03, "pixel_luma": 235}
}
```

On clear, same topic:

```json
{"camera":"camera","event":"glare_cleared","state":"OFF","timestamp":"2026-01-15T01:05:10.000Z","metrics":{"mean_luma":47.2,"bright_ratio":0.0},"thresholds":{"mean_luma":85.0,"bright_ratio":0.03,"pixel_luma":235}}
```

With `LS_MQTT_PAYLOAD_FORMAT=text` the payload is `ON` or `OFF`.

### Home Assistant

With `LS_HA_DISCOVERY_ENABLED=true` Home Assistant MQTT discovery creates a device `LightSentinel <LS_CAMERA_NAME>` with a `binary_sensor` named `Glare` (`has_entity_name`, `device_class: tamper`, supported by Alarmo; `light` is not):

- `state_topic` = `LS_MQTT_TOPIC`
- `value_template` = `{{ value_json.state }}` (JSON format only)
- availability topic `<LS_MQTT_TOPIC>/availability` (`online`/`offline`, MQTT Last Will)
- discovery config published retained; `online` on connect, `offline` on graceful stop or container loss

The sensor can be added as a sensor in Alarmo. It stays `on` while glare persists and turns `off` after the clear delay. After startup it may report `unknown` until the first ON/OFF event.

## Docker

```bash
docker build -t lightsentinel:latest .

docker run -d --name lightsentinel --restart unless-stopped \
  -e LS_RTSP_URL='rtsp://user:password@camera.local:554/substream' \
  -e LS_MQTT_HOST='broker.local' \
  -e LS_MQTT_TOPIC='lightsentinel/glare' \
  -e LS_TIMEZONE='Europe/Rome' \
  -e LS_LOCATION_LAT='45.07' \
  -e LS_LOCATION_LON='7.69' \
  lightsentinel:latest
```

With Docker Compose, export variables in the environment or use an untracked `.env` next to `docker-compose.yml`:

```bash
export LS_RTSP_URL='rtsp://user:password@camera.local:554/substream'
export LS_MQTT_HOST='broker.local'
export LS_TIMEZONE='Europe/Rome'
export LS_LOCATION_LAT='45.07'
export LS_LOCATION_LON='7.69'
docker compose up -d --build
```

Notes:

- Compose uses host networking so `localhost` reaches the host MQTT broker; with plain `docker run`, add `--network host` or use the host LAN IP.
- Container runs as non-root (UID/GID 1000); includes `ffmpeg`, `tzdata`, `ca-certificates`.
- Healthcheck runs `python3 -m lightsentinel.health` against `/tmp/lightsentinel-heartbeat`.
- `SIGTERM`/`SIGINT` close ffmpeg and disconnect MQTT cleanly.

## Threshold tuning

Thresholds depend on scene and camera. To inspect raw values without generating events:

```bash
-e LS_LOG_LEVEL=DEBUG -e LS_GLARE_MEAN_THRESHOLD=256 -e LS_GLARE_BRIGHT_RATIO_THRESHOLD=1
```

Logs show `Frame metrics: mean_luma=... bright_ratio=...` once per second. Pick thresholds above normal scene values and below glare values; tune `LS_GLARE_ON_SECONDS`/`LS_GLARE_OFF_SECONDS` for persistence.

Example: stable night scene around mean 50 and bright ratio 0; strong lights raise mean to 110–135 (auto-exposure compensates) with ratio 0.02–0.06. Defaults (`85` and `0.03`) target that pattern. Use the RTSP substream to cut CPU and bandwidth.

## Development and tests

```
lightsentinel/
  app.py              night/day loop, capture session, events
  config.py           LS_* env parsing, validation, defaults, enums
  detector.py         frame metrics + hysteresis state machine
  health.py           heartbeat writer and Docker healthcheck entry
  night.py            night window (astral or fixed hours) + padding
  stream.py           ffmpeg process driver, frame reader, watchdog
  mqtt_publisher.py   paho-mqtt, payloads, Home Assistant discovery
  redact.py           credential masking in logs
tests/                unit tests (unittest)
Dockerfile
docker-compose.yml
requirements.txt
```

Unit tests (no network or camera required):

```bash
docker build -t lightsentinel:latest .
docker run --rm --entrypoint python3 \
  -v "$PWD/tests:/app/tests:ro" lightsentinel:latest \
  -m unittest discover -s tests -t . -v
```

## Notes

- One instance handles multiple RTSP cameras (one thread and one active ffmpeg per camera at night).
- Environment variables are read at startup: restart the container after changes.
- Code contains no camera URLs or credentials.
