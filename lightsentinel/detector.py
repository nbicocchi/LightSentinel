"""Saturated blob metrics and glare state machine."""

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
    blob_ratio: float


@dataclass(frozen=True)
class GlareThresholds:
    pixel_luma: int
    blob_ratio: float

    def is_glare(self, metrics: FrameMetrics) -> bool:
        """A frame is a glare candidate when the largest blob is big enough."""
        return metrics.blob_ratio >= self.blob_ratio


@dataclass(frozen=True)
class DetectorEvent:
    kind: EventKind
    state: EventState
    metrics: FrameMetrics


def _largest_blob(
    data: bytes, width: int, height: int, pixel_threshold: int
) -> int:
    """Largest 4-connected component of saturated pixels."""
    total = width * height
    mask = bytearray(1 if value >= pixel_threshold else 0 for value in data)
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
    """Ratio of the largest saturated blob to the whole frame."""
    expected = width * height
    if width <= 0 or height <= 0 or len(data) != expected:
        raise ValueError("invalid frame size")

    largest = _largest_blob(data, width, height, pixel_threshold)
    return FrameMetrics(blob_ratio=largest / expected)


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
