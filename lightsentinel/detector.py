"""Saturated blob metric and jump-based glare detector."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

DEFAULT_COOLDOWN_SECONDS = 60.0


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
    rise: float
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS

    def is_jump(self, metrics: FrameMetrics, baseline: float) -> bool:
        """Total blob area rising fast enough versus baseline."""
        return metrics.blob_ratio - baseline >= self.rise


@dataclass(frozen=True)
class DetectorEvent:
    kind: EventKind
    state: EventState
    metrics: FrameMetrics


def _sum_blobs(mask: bytearray, width: int, height: int) -> int:
    """Sum the areas of all 4-connected components of set pixels."""
    total = width * height
    visited = bytearray(total)
    area = 0

    for start in range(total):
        if not mask[start] or visited[start]:
            continue

        visited[start] = 1
        stack = [start]
        while stack:
            index = stack.pop()
            area += 1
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

    return area


def analyze_frame(
    data: bytes, width: int, height: int, pixel_threshold: int
) -> FrameMetrics:
    """Total saturated blob area as a fraction of the whole frame."""
    total = width * height
    if width <= 0 or height <= 0 or len(data) != total:
        raise ValueError("invalid frame size")

    mask = bytearray(1 if value >= pixel_threshold else 0 for value in data)
    saturated = _sum_blobs(mask, width, height)
    return FrameMetrics(blob_ratio=saturated / total)


class GlareDetector:
    """Jump detector: one-frame ON pulse, then OFF and cooldown silence.

    A rising total blob area above thresholds emits ON. The next frame
    always emits OFF. No new ON until cooldown_seconds have elapsed.
    """

    def __init__(self, thresholds: GlareThresholds) -> None:
        self._thresholds = thresholds
        self._prev_blob: float | None = None
        self._output_on = False
        self._cooldown_until: float | None = None
        self._last_update: float | None = None
        self._last_metrics: FrameMetrics | None = None
        self._last_rise = 0.0

    @property
    def last_rise(self) -> float:
        """Blob ratio change versus the previous frame (last update)."""
        return self._last_rise

    def reset(self) -> DetectorEvent | None:
        """Clear history; return OFF if the current output is ON."""
        event = None
        if self._output_on and self._last_metrics is not None:
            event = DetectorEvent(
                EventKind.GLARE_CLEARED, EventState.OFF, self._last_metrics
            )
        self._prev_blob = None
        self._output_on = False
        self._cooldown_until = None
        self._last_update = None
        self._last_metrics = None
        self._last_rise = 0.0
        return event

    def update(
        self, metrics: FrameMetrics, now: float
    ) -> DetectorEvent | None:
        if self._last_update is not None and now < self._last_update:
            raise ValueError("now must be monotonic")
        self._last_update = now
        # First reading after start/reset is always the baseline.
        if self._prev_blob is None:
            self._prev_blob = metrics.blob_ratio
            self._last_metrics = metrics
            self._last_rise = 0.0
            return None

        baseline = self._prev_blob
        rise = metrics.blob_ratio - baseline
        jump = self._thresholds.is_jump(metrics, baseline)
        self._prev_blob = metrics.blob_ratio
        self._last_metrics = metrics
        self._last_rise = rise

        if self._output_on:
            self._output_on = False
            return DetectorEvent(EventKind.GLARE_CLEARED, EventState.OFF, metrics)

        in_cooldown = (
            self._cooldown_until is not None and now < self._cooldown_until
        )
        if jump and not in_cooldown:
            self._output_on = True
            self._cooldown_until = now + self._thresholds.cooldown_seconds
            return DetectorEvent(EventKind.GLARE_DETECTED, EventState.ON, metrics)
        return None
