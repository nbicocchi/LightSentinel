"""Explicit daily night window (local start and end times)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

DEFAULT_NIGHT_START = "20:00"
DEFAULT_NIGHT_END = "06:00"
_DATE_OFFSETS = range(-1, 2)


class NightScheduleError(ValueError):
    """Invalid night window configuration."""


def parse_hhmm(value: str) -> time:
    """Parse 24-hour 'HH:MM' into time."""
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise NightScheduleError(f"invalid time {value!r}: expected HH:MM")

    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        raise NightScheduleError(f"invalid time {value!r}: expected HH:MM") from None

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise NightScheduleError(
            f"invalid time {value!r}: expected HH:MM (00:00-23:59)"
        )
    return time(hour, minute)


@dataclass(frozen=True)
class _NightWindow:
    start: datetime
    end: datetime


class NightSchedule:
    """Night window from explicit local start/end times.

    Crossing midnight when end <= start. Start inclusive, end exclusive.
    """

    def __init__(
        self,
        *,
        tz,
        start: str = DEFAULT_NIGHT_START,
        end: str = DEFAULT_NIGHT_END,
    ) -> None:
        self._tz = tz
        self._start = parse_hhmm(start)
        self._end = parse_hhmm(end)
        if self._start == self._end:
            raise NightScheduleError("night start and end must differ")

    def _window_for_date(self, local_date: date) -> _NightWindow:
        start = datetime.combine(local_date, self._start, tzinfo=self._tz)
        end_date = local_date
        if self._end <= self._start:
            end_date += timedelta(days=1)
        end = datetime.combine(end_date, self._end, tzinfo=self._tz)
        return _NightWindow(start=start, end=end)

    def _candidate_windows(self, now: datetime) -> list[_NightWindow]:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        local_date = now.astimezone(self._tz).date()
        return [
            self._window_for_date(local_date + timedelta(days=offset))
            for offset in _DATE_OFFSETS
        ]

    def is_active(self, now: datetime) -> bool:
        """True inside the night window (start inclusive, end exclusive)."""
        return any(
            window.start <= now < window.end
            for window in self._candidate_windows(now)
        )

    def next_transition(self, now: datetime) -> datetime:
        """Next instant when night/day state changes."""
        boundaries = [
            boundary
            for window in self._candidate_windows(now)
            for boundary in (window.start, window.end)
        ]
        future = [boundary for boundary in boundaries if boundary > now]
        if not future:
            raise NightScheduleError("cannot determine next night/day transition")
        return min(future)
