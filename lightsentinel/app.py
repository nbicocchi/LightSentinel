"""Runtime orchestration.

main() -> _run()
             |  one thread per camera
             +--> NightSchedule   night window (astral or fixed hours)
             +--> FrameSource     ffmpeg/RTSP frame driver
             +--> GlareDetector   frame metrics + hysteresis state machine
             +--> MqttPublisher   MQTT events + Home Assistant discovery
             +--> health          heartbeat for Docker healthcheck
"""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
from datetime import datetime, timezone

from . import __version__
from .config import CameraConfig, Config, ConfigError, LogLevel, load_config
from .detector import (
    DEFAULT_MAX_GAP_SECONDS,
    GlareDetector,
    GlareThresholds,
    analyze_frame,
)
from .health import touch_heartbeat
from .mqtt_publisher import MqttPublisher
from .night import NightSchedule
from .stream import FrameSource, StreamSettings

log = logging.getLogger("lightsentinel")

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
LOG_DATEFMT = "%Y-%m-%dT%H:%M:%S%z"
HEARTBEAT_INTERVAL_SECONDS = 1.0
RESTART_DELAY_SECONDS = 2.0
POLL_INTERVAL_SECONDS = 1.0
MIN_DAY_SLEEP_SECONDS = 0.5
DAY_SLEEP_MAX_SECONDS = 30.0


def _configure_logging(level: LogLevel) -> None:
    logging.basicConfig(
        level=level.value, format=LOG_FORMAT, datefmt=LOG_DATEFMT
    )


class _CaptureRun:
    """One RTSP capture session; returns True when ffmpeg must restart."""

    def __init__(
        self,
        cfg: Config,
        camera: CameraConfig,
        stop_event: threading.Event,
        detector: GlareDetector,
        thresholds: GlareThresholds,
        publisher: MqttPublisher,
        schedule: NightSchedule | None,
    ) -> None:
        self._cfg = cfg
        self._camera = camera
        self._stop_event = stop_event
        self._detector = detector
        self._thresholds = thresholds
        self._publisher = publisher
        self._schedule = schedule
        self._source = FrameSource(
            StreamSettings(
                rtsp_url=camera.rtsp_url,
                transport=camera.rtsp_transport,
                sample_fps=camera.sample_fps,
                width=camera.frame_width,
                height=camera.frame_height,
                stall_timeout_seconds=camera.stall_timeout_seconds,
            )
        )
        self._first_frame_at: float | None = None
        self._last_activity = 0.0

    def run(self) -> bool:
        self._source.start()
        pending = self._detector.reset()
        if pending is not None:
            self._publish_event(pending)
        try:
            return self._loop()
        finally:
            self._source.stop()
            cleared = self._detector.reset()
            if cleared is not None:
                self._publish_event(cleared)

    def _loop(self) -> bool:
        self._first_frame_at = None
        self._last_activity = time.monotonic()

        while not self._stop_event.is_set():
            if self._schedule is not None and not self._schedule.is_active(
                datetime.now(self._cfg.tzinfo)
            ):
                log.info(
                    "[%s] Night window ended: closing RTSP stream", self._camera.name
                )
                return False

            touch_heartbeat()
            frame = self._source.get_frame(timeout=POLL_INTERVAL_SECONDS)
            if self._stop_event.is_set():
                return False

            mono = time.monotonic()
            if frame is not None:
                self._last_activity = mono
                self._handle_frame(frame.data, mono)

            failure = self._failure(mono)
            if failure is not None:
                log.warning("[%s] %s", self._camera.name, failure)
                return True

        return False

    def _handle_frame(self, data: bytes, mono: float) -> None:
        if self._first_frame_at is None:
            self._first_frame_at = mono
            log.debug(
                "[%s] First frame received; ignoring next %.1fs (warmup)",
                self._camera.name,
                self._camera.warmup_seconds,
            )

        if mono - self._first_frame_at < self._camera.warmup_seconds:
            return

        metrics = analyze_frame(
            data,
            self._camera.frame_width,
            self._camera.frame_height,
            self._thresholds.pixel_luma,
        )
        log.debug(
            "[%s] Frame metrics: blob_ratio=%.4f color_ratio=%.4f",
            self._camera.name,
            metrics.blob_ratio,
            metrics.color_ratio,
        )

        event = self._detector.update(metrics, mono)
        if event is not None:
            self._publish_event(event)

    def _publish_event(self, event) -> None:
        log.info(
            "[%s] Event %s (state=%s, blob_ratio=%.4f, color_ratio=%.4f)",
            self._camera.name,
            event.kind.value,
            event.state.value,
            event.metrics.blob_ratio,
            event.metrics.color_ratio,
        )
        self._publisher.publish_event(event, datetime.now(timezone.utc))

    def _failure(self, mono: float) -> str | None:
        if not self._source.is_running:
            details = self._source.failure_details()
            return (
                f"ffmpeg exited unexpectedly ({details}); "
                f"restarting in {RESTART_DELAY_SECONDS:.0f}s"
            )

        stalled_for = mono - self._last_activity
        if stalled_for > self._camera.stall_timeout_seconds:
            return f"No frame for {stalled_for:.0f}s; restarting RTSP stream"
        return None


def _wait_restart(
    stop_event: threading.Event, schedule: NightSchedule | None, tz
) -> bool:
    touch_heartbeat()
    stop_event.wait(RESTART_DELAY_SECONDS)
    if stop_event.is_set():
        return False
    return schedule is None or schedule.is_active(datetime.now(tz))


def _run_stream_session(
    cfg: Config,
    camera: CameraConfig,
    stop_event: threading.Event,
    detector: GlareDetector,
    thresholds: GlareThresholds,
    publisher: MqttPublisher,
    schedule: NightSchedule | None,
) -> None:
    """Keep RTSP capture alive until night ends or stop is requested."""
    attempt = 0

    while not stop_event.is_set():
        if schedule is not None and not schedule.is_active(datetime.now(cfg.tzinfo)):
            return

        attempt += 1
        label = "started" if attempt == 1 else f"restarted (attempt {attempt})"
        log.info("[%s] RTSP stream %s", camera.name, label)

        capture = _CaptureRun(
            cfg, camera, stop_event, detector, thresholds, publisher, schedule
        )
        if not capture.run() or not _wait_restart(stop_event, schedule, cfg.tzinfo):
            return


def _run_camera(
    cfg: Config, camera: CameraConfig, stop_event: threading.Event
) -> None:
    thresholds = GlareThresholds(
        pixel_luma=camera.glare_pixel_threshold,
        blob_ratio=camera.glare_blob_ratio_threshold,
        max_color_ratio=camera.glare_max_color_ratio,
    )
    schedule = None
    if cfg.night_enabled:
        schedule = NightSchedule(
            tz=cfg.tzinfo,
            lat=cfg.location_lat,
            lon=cfg.location_lon,
            fixed_start=cfg.night_start,
            fixed_end=cfg.night_end,
            padding_minutes=cfg.night_padding_minutes,
        )
    detector = GlareDetector(
        thresholds,
        on_seconds=camera.glare_on_seconds,
        off_seconds=camera.glare_off_seconds,
        max_gap_seconds=max(
            DEFAULT_MAX_GAP_SECONDS, DEFAULT_MAX_GAP_SECONDS / camera.sample_fps
        ),
    )
    publisher = MqttPublisher(cfg, camera, thresholds)
    publisher.start()
    last_active: bool | None = None

    try:
        while not stop_event.is_set():
            touch_heartbeat()
            if schedule is None:
                if last_active is None:
                    log.info(
                        "[%s] Night window disabled: analyzing continuously",
                        camera.name,
                    )
                active = True
            else:
                now = datetime.now(cfg.tzinfo)
                active = schedule.is_active(now)
                if active != last_active:
                    if active:
                        log.info(
                            "[%s] Night window active: starting analysis",
                            camera.name,
                        )
                    else:
                        nxt = schedule.next_transition(now)
                        log.info(
                            "[%s] Outside night window: paused until %s",
                            camera.name,
                            nxt.isoformat(timespec="minutes"),
                        )
            last_active = active

            if active:
                _run_stream_session(
                    cfg, camera, stop_event, detector, thresholds, publisher, schedule
                )
                continue

            nxt = schedule.next_transition(now)
            wait = min(
                max((nxt - now).total_seconds(), MIN_DAY_SLEEP_SECONDS),
                DAY_SLEEP_MAX_SECONDS,
            )
            stop_event.wait(wait)
        log.info("[%s] Stopping", camera.name)
    finally:
        publisher.stop()


def _run(cfg: Config, stop_event: threading.Event) -> int:
    errors: list[BaseException] = []

    def _worker(camera: CameraConfig) -> None:
        try:
            _run_camera(cfg, camera, stop_event)
        except Exception as exc:
            log.exception("[%s] Fatal error", camera.name)
            errors.append(exc)
            stop_event.set()

    threads = [
        threading.Thread(
            target=_worker, args=(camera,), name=f"camera-{camera.camera_id}"
        )
        for camera in cfg.cameras
    ]
    for thread in threads:
        thread.start()

    try:
        while not stop_event.is_set():
            touch_heartbeat()
            stop_event.wait(HEARTBEAT_INTERVAL_SECONDS)
        log.info("Stopping")
    finally:
        stop_event.set()
        for thread in threads:
            thread.join()
    return 1 if errors else 0


def main() -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        logging.basicConfig(
            level=LogLevel.ERROR.value, format=LOG_FORMAT, datefmt=LOG_DATEFMT
        )
        log.error("Invalid configuration: %s", exc)
        return 2

    _configure_logging(cfg.log_level)
    log.info("LightSentinel %s started", __version__)
    log.info(
        "Configuration: %s",
        json.dumps(cfg.redacted_summary(), ensure_ascii=False, sort_keys=True),
    )

    stop_event = threading.Event()

    def _handle_signal(signum, _frame) -> None:
        try:
            name = signal.Signals(signum).name
        except ValueError:
            name = str(signum)
        log.info("Received %s: stopping", name)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        return _run(cfg, stop_event)
    except Exception:
        log.exception("Fatal error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
