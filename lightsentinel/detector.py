"""Saturated blob metrics and glare state machine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum

DEFAULT_MAX_GAP_SECONDS = 3.0
RGB_CHANNELS = 3
LUMA_R, LUMA_G, LUMA_B = 299, 587, 114
LUMA_SCALE = 1000
CHROMA_DIFF_THRESHOLD = 25
DEFAULT_MAX_COLOR_RATIO = 0.02


class _FrameClass(Enum):
    NORMAL = 0
    GLARE = 1


class _Mode(Enum):
    IDLE = 0
    ACTIVE = 1
    LATCHED = 2


class EventState(StrEnum):
    ON = "ON"
    OFF = "OFF"


class EventKind(StrEnum):
    GLARE_DETECTED = "glare_detected"
    GLARE_CLEARED = "glare_cleared"


@dataclass(frozen=True)
class FrameMetrics:
    blob_ratio: float
    color_ratio: float = 0.0


@dataclass(frozen=True)
class GlareThresholds:
    pixel_luma: int
    blob_ratio: float
    max_color_ratio: float = DEFAULT_MAX_COLOR_RATIO

    def is_glare(self, metrics: FrameMetrics) -> bool:
        """Glare candidate: enough saturated blob and no daylight color."""
        return (
            metrics.blob_ratio >= self.blob_ratio
            and metrics.color_ratio < self.max_color_ratio
        )


@dataclass(frozen=True)
class DetectorEvent:
    kind: EventKind
    state: EventState
    metrics: FrameMetrics


def _largest_blob(mask: bytearray, width: int, height: int) -> int:
    """Largest 4-connected component of set pixels."""
    total = width * height
    visited = bytearray(total)
    largest = 0

    for start in range(total):
        if not mask[start] or visited[start]:
            continue

        visited[start] = 1
        stack = [start]
        size = 0
        while stack:
            index = stack.pop()
            size += 1
            x = index % width

            if x > 0 and mask[index - 1] and not visited[index - 1]:
                visited[index - 1] = 1
                stack.append(index - 1)
            if x + 1 < width and mask[index + 1] and not visited[index + 1]:
                visited[index + 1] = 1
                stack.append(index + 1)
            if index >= width and mask[index - width] and not visited[index - width]:
                visited[index - width] = 1
                stack.append(index - width)
            if (
                index + width < total
                and mask[index + width]
                and not visited[index + width]
            ):
                visited[index + width] = 1
                stack.append(index + width)

        if size > largest:
            largest = size
    return largest


def analyze_frame(
    data: bytes, width: int, height: int, pixel_threshold: int
) -> FrameMetrics:
    """Saturated blob ratio and color ratio for an RGB frame.

    color_ratio is the fraction of chromatic pixels (max-min RGB >= 25).
    """
    total = width * height
    expected = total * RGB_CHANNELS
    if width <= 0 or height <= 0 or len(data) != expected:
        raise ValueError("invalid frame size")

    mask = bytearray(total)
    colored = 0
    for index in range(total):
        offset = index * RGB_CHANNELS
        r, g, b = data[offset], data[offset + 1], data[offset + 2]
        luma = (r * LUMA_R + g * LUMA_G + b * LUMA_B) // LUMA_SCALE
        if luma >= pixel_threshold:
            mask[index] = 1
        if max(r, g, b) - min(r, g, b) >= CHROMA_DIFF_THRESHOLD:
            colored += 1

    largest = _largest_blob(mask, width, height)
    return FrameMetrics(
        blob_ratio=largest / total, color_ratio=colored / total
    )


class GlareDetector:
    """Glare state machine with a timed ON pulse.

    IDLE --(glare for on_seconds)--> ACTIVE  (glare_detected / ON)
    ACTIVE --(off_seconds elapsed)--> IDLE | LATCHED (glare_cleared / OFF)
    LATCHED --(normal frame)--> IDLE

    LATCHED prevents re-triggering while the same blob persists.
    Gaps longer than max_gap_seconds end an ACTIVE pulse.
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
        self._mode = _Mode.IDLE
        self._candidate_since: float | None = None
        self._active_since: float | None = None
        self._last_update: float | None = None
        self._last_metrics: FrameMetrics | None = None

    def reset(self) -> DetectorEvent | None:
        """Clear state; return an OFF event if a pulse was active."""
        event = None
        if self._mode is _Mode.ACTIVE and self._last_metrics is not None:
            event = DetectorEvent(
                EventKind.GLARE_CLEARED, EventState.OFF, self._last_metrics
            )
        self._mode = _Mode.IDLE
        self._candidate_since = None
        self._active_since = None
        self._last_update = None
        self._last_metrics = None
        return event

    def update(self, metrics: FrameMetrics, now: float) -> DetectorEvent | None:
        """Process one frame at monotonic time now (seconds)."""
        frame_class = (
            _FrameClass.GLARE
            if self._thresholds.is_glare(metrics)
            else _FrameClass.NORMAL
        )
        if self._last_update is not None:
            elapsed = now - self._last_update
            if elapsed < 0:
                raise ValueError("now must be monotonic")
            if elapsed > self._max_gap_seconds:
                self._candidate_since = None
                self._last_update = now
                self._last_metrics = metrics
                if self._mode is _Mode.ACTIVE:
                    return self._emit_off(metrics, frame_class)
        self._last_update = now
        self._last_metrics = metrics

        if self._mode is _Mode.ACTIVE:
            if (
                self._active_since is not None
                and now - self._active_since >= self._off_seconds
            ):
                return self._emit_off(metrics, frame_class)
            return None

        if self._mode is _Mode.LATCHED:
            if frame_class is _FrameClass.NORMAL:
                self._mode = _Mode.IDLE
                self._candidate_since = None
            return None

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

        self._mode = _Mode.ACTIVE
        self._active_since = now
        self._candidate_since = None
        return DetectorEvent(EventKind.GLARE_DETECTED, EventState.ON, metrics)

    def _emit_off(
        self, metrics: FrameMetrics, frame_class: _FrameClass
    ) -> DetectorEvent:
        self._mode = (
            _Mode.LATCHED if frame_class is _FrameClass.GLARE else _Mode.IDLE
        )
        self._candidate_since = None
        self._active_since = None
        return DetectorEvent(EventKind.GLARE_CLEARED, EventState.OFF, metrics)
