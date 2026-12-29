"""Grayscale frame metrics and glare state machine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum

DEFAULT_MAX_GAP_SECONDS = 3.0


class _FrameClass(Enum):
    NORMAL = 0
    GLARE = 1


class EventState(StrEnum):
    ON = "ON"
    OFF = "OFF"


class EventKind(StrEnum):
    GLARE_DETECTED = "glare_detected"
    GLARE_CLEARED = "glare_cleared"


@dataclass(frozen=True)
class FrameMetrics:
    mean_luma: float
    bright_ratio: float


@dataclass(frozen=True)
class GlareThresholds:
    mean_luma: float
    pixel_luma: int
    bright_ratio: float

    def is_glare(self, metrics: FrameMetrics) -> bool:
        """A frame is a glare candidate when either threshold is met."""
        return (
            metrics.mean_luma >= self.mean_luma
            or metrics.bright_ratio >= self.bright_ratio
        )


@dataclass(frozen=True)
class DetectorEvent:
    kind: EventKind
    state: EventState
    metrics: FrameMetrics


def analyze_frame(data: bytes, pixel_threshold: int) -> FrameMetrics:
    """Compute mean luma (0-255) and bright pixel ratio for a gray frame."""
    total = len(data)
    if total == 0:
        raise ValueError("empty frame")

    mean_luma = sum(data) / total
    bright_pixels = sum(1 for value in data if value >= pixel_threshold)
    return FrameMetrics(mean_luma=mean_luma, bright_ratio=bright_pixels / total)


class GlareDetector:
    """Glare state machine with temporal hysteresis.

    OFF --(glare for on_seconds)--> ON   (glare_detected)
    ON  --(normal for off_seconds)--> OFF (glare_cleared)

    Gaps longer than max_gap_seconds reset pending timers, not the state.
    """

    def __init__(
        self,
        thresholds: GlareThresholds,
        on_seconds: float,
        off_seconds: float,
        max_gap_seconds: float = DEFAULT_MAX_GAP_SECONDS,
    ) -> None:
        if on_seconds < 0 or off_seconds < 0:
            raise ValueError("on_seconds and off_seconds must be >= 0")
        if max_gap_seconds <= 0:
            raise ValueError("max_gap_seconds must be > 0")

        self._thresholds = thresholds
        self._on_seconds = on_seconds
        self._off_seconds = off_seconds
        self._max_gap_seconds = max_gap_seconds
        self._glaring = False
        self._candidate_since: float | None = None
        self._calm_since: float | None = None
        self._last_update: float | None = None

    def reset(self) -> None:
        self._glaring = False
        self._reset_timers()
        self._last_update = None

    def _reset_timers(self) -> None:
        self._candidate_since = None
        self._calm_since = None

    def update(self, metrics: FrameMetrics, now: float) -> DetectorEvent | None:
        """Process one frame at monotonic time now (seconds)."""
        if self._last_update is not None:
            elapsed = now - self._last_update
            if elapsed < 0:
                raise ValueError("now must be monotonic")
            if elapsed > self._max_gap_seconds:
                # Stream gap: do not accumulate dwell time across it.
                self._reset_timers()
        self._last_update = now

        frame_class = (
            _FrameClass.GLARE
            if self._thresholds.is_glare(metrics)
            else _FrameClass.NORMAL
        )
        if self._glaring:
            return self._update_glaring(frame_class, metrics, now)
        return self._update_idle(frame_class, metrics, now)

    def _update_idle(
        self, frame_class: _FrameClass, metrics: FrameMetrics, now: float
    ) -> DetectorEvent | None:
        if frame_class is not _FrameClass.GLARE:
            self._candidate_since = None
            return None

        if self._candidate_since is None:
            self._candidate_since = now
        if now - self._candidate_since < self._on_seconds:
            return None

        self._glaring = True
        self._reset_timers()
        return DetectorEvent(EventKind.GLARE_DETECTED, EventState.ON, metrics)

    def _update_glaring(
        self, frame_class: _FrameClass, metrics: FrameMetrics, now: float
    ) -> DetectorEvent | None:
        if frame_class is _FrameClass.GLARE:
            self._calm_since = None
            return None

        if self._calm_since is None:
            self._calm_since = now
        if now - self._calm_since < self._off_seconds:
            return None

        self._glaring = False
        self._reset_timers()
        return DetectorEvent(EventKind.GLARE_CLEARED, EventState.OFF, metrics)
