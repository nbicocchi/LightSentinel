"""Runtime orchestration.

main() -> _run() -> _run_camera()
             +--> NightSchedule   explicit start/end night window
             +--> FrameSource     ffmpeg/RTSP frame driver
             +--> GlareDetector   blob-area rise detector with cooldown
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
from .config import Config, ConfigError, LogLevel, load_config
from .detector import DetectorEvent, GlareDetector, GlareThresholds, analyze_frame
from .health import touch_heartbeat
from .mqtt_publisher import MqttPublisher
from .night import NightSchedule
from .stream import FrameSource, StreamSettings

log = logging.getLogger("lightsentinel")

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
LOG_DATEFMT = "%Y-%m-%dT%H:%M:%S%z"
RESTART_DELAY_SECONDS = 2.0
POLL_INTERVAL_SECONDS = 1.0
MIN_DAY_SLEEP_SECONDS = 0.5
DAY_SLEEP_MAX_SECONDS = 30.0


def _configure_logging(level: LogLevel) -> None:
    logging.basicConfig(level=level.value, format=LOG_FORMAT, datefmt=LOG_DATEFMT)


class _CaptureRun:
    """One RTSP capture session; returns True when ffmpeg must restart."""

    def __init__(
        self,
        cfg: Config,
        stop_event: threading.Event,
        detector: GlareDetector,
        thresholds: GlareThresholds,
        publisher: MqttPublisher,
        schedule: NightSchedule | None,
    ) -> None:
        self._cfg = cfg
        self._stop_event = stop_event
        self._detector = detector
        self._thresholds = thresholds
        self._publisher = publisher
        self._schedule = schedule
        self._source = FrameSource(
            StreamSettings(
                rtsp_url=cfg.rtsp_url,
                transport=cfg.rtsp_transport,
                sample_fps=cfg.sample_fps,
                width=cfg.frame_width,
                height=cfg.frame_height,
                stall_timeout_seconds=cfg.stall_timeout_seconds,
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
                    "[%s] Night window ended: closing RTSP stream",
                    self._cfg.camera_name,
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
                log.warning("[%s] %s", self._cfg.camera_name, failure)
                return True

        return False

    def _fraction(self, ratio: float) -> str:
        total = self._cfg.frame_width * self._cfg.frame_height
        return f"{round(ratio * total)}/{total}"

    def _metrics_text(self, blob_ratio: float, rise: float) -> str:
        total = self._cfg.frame_width * self._cfg.frame_height
        rise_px = round(rise * total)
        rise_max = round(self._thresholds.rise * total)
        return (
            f"blob_ratio={blob_ratio:.4f} ({self._fraction(blob_ratio)}) "
            f"rise={rise:.4f} ({rise_px}/{rise_max})"
        )

    def _handle_frame(self, data: bytes, mono: float) -> None:
        if self._first_frame_at is None:
            self._first_frame_at = mono
            log.debug(
                "[%s] First frame received; ignoring next %.1fs (warmup)",
                self._cfg.camera_name,
                self._cfg.warmup_seconds,
            )

        if mono - self._first_frame_at < self._cfg.warmup_seconds:
            return

        metrics = analyze_frame(
            data,
            self._cfg.frame_width,
            self._cfg.frame_height,
            self._thresholds.pixel_luma,
        )
        event = self._detector.update(metrics, mono)
        rise = self._detector.last_rise
        log.debug(
            "[%s] Frame metrics: %s",
            self._cfg.camera_name,
            self._metrics_text(metrics.blob_ratio, rise),
        )
        if event is not None:
            self._publish_event(event, rise)

    def _publish_event(self, event: DetectorEvent, rise: float = 0.0) -> None:
        log.info(
            "[%s] Event %s (state=%s, %s)",
            self._cfg.camera_name,
            event.kind.value,
            event.state.value,
            self._metrics_text(event.metrics.blob_ratio, rise),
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
        if stalled_for > self._cfg.stall_timeout_seconds:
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
        log.info("[%s] RTSP stream %s", cfg.camera_name, label)

        capture = _CaptureRun(
            cfg, stop_event, detector, thresholds, publisher, schedule
        )
        if not capture.run() or not _wait_restart(stop_event, schedule, cfg.tzinfo):
            return


def _run_camera(cfg: Config, stop_event: threading.Event) -> None:
    thresholds = GlareThresholds(
        pixel_luma=cfg.glare_pixel_threshold,
        rise=cfg.glare_rise_threshold,
        cooldown_seconds=cfg.glare_cooldown_seconds,
    )
    schedule = None
    if cfg.night_enabled:
        schedule = NightSchedule(
            tz=cfg.tzinfo, start=cfg.night_start, end=cfg.night_end
        )
    detector = GlareDetector(thresholds)
    publisher = MqttPublisher(cfg, thresholds)
    publisher.start()
    last_active: bool | None = None

    try:
        while not stop_event.is_set():
            touch_heartbeat()
            if schedule is None:
                if last_active is None:
                    log.info(
                        "[%s] Night window disabled: analyzing continuously",
                        cfg.camera_name,
                    )
                active = True
            else:
                now = datetime.now(cfg.tzinfo)
                active = schedule.is_active(now)
                if active != last_active:
                    if active:
                        log.info(
                            "[%s] Night window active: starting analysis",
                            cfg.camera_name,
                        )
                    else:
                        nxt = schedule.next_transition(now)
                        log.info(
                            "[%s] Outside night window: paused until %s",
                            cfg.camera_name,
                            nxt.isoformat(timespec="minutes"),
                        )
            last_active = active

            if active:
                _run_stream_session(
                    cfg, stop_event, detector, thresholds, publisher, schedule
                )
                continue

            nxt = schedule.next_transition(now)
            wait = min(
                max((nxt - now).total_seconds(), MIN_DAY_SLEEP_SECONDS),
                DAY_SLEEP_MAX_SECONDS,
            )
            stop_event.wait(wait)
        log.info("[%s] Stopping", cfg.camera_name)
    finally:
        publisher.stop()


def _run(cfg: Config, stop_event: threading.Event) -> int:
    _run_camera(cfg, stop_event)
    return 0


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
