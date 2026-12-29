"""Night window: sunset/sunrise (astral) or fixed hours, with padding."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from astral import Observer
from astral.sun import sunrise, sunset

DEFAULT_NIGHT_START = "20:00"
DEFAULT_NIGHT_END = "06:00"
DEFAULT_NIGHT_PADDING_MINUTES = 30
_DATE_OFFSETS = range(-2, 3)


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
    """Night detection from sun times or fixed hours.

    Sun mode: night of date D spans [sunset(D) - padding, sunrise(D + 1) + padding].
    Fixed mode: [start - padding, end + padding]; crossing midnight if end <= start.
    Polar days without sunrise/sunset fall back to the fixed window.
    """

    def __init__(
        self,
        *,
        tz,
        lat: float | None = None,
        lon: float | None = None,
        fixed_start: str = DEFAULT_NIGHT_START,
        fixed_end: str = DEFAULT_NIGHT_END,
        padding_minutes: int = DEFAULT_NIGHT_PADDING_MINUTES,
    ) -> None:
        if (lat is None) != (lon is None):
            raise NightScheduleError("latitude and longitude must both be set")
        if lat is not None and not (-90.0 <= lat <= 90.0):
            raise NightScheduleError("latitude out of range (-90..90)")
        if lon is not None and not (-180.0 <= lon <= 180.0):
            raise NightScheduleError("longitude out of range (-180..180)")
        if padding_minutes < 0:
            raise NightScheduleError("night padding cannot be negative")

        self._tz = tz
        self._observer = (
            Observer(latitude=lat, longitude=lon)
            if lat is not None and lon is not None
            else None
        )
        self._fixed_start = parse_hhmm(fixed_start)
        self._fixed_end = parse_hhmm(fixed_end)
        if self._fixed_start == self._fixed_end:
            raise NightScheduleError("night start and end must differ")
        self._padding = timedelta(minutes=padding_minutes)
        self._cache: dict[date, _NightWindow] = {}

    def _fixed_window(self, local_date: date) -> _NightWindow:
        start = (
            datetime.combine(local_date, self._fixed_start, tzinfo=self._tz)
            - self._padding
        )
        end_date = local_date
        if self._fixed_end <= self._fixed_start:
            end_date += timedelta(days=1)
        end = (
            datetime.combine(end_date, self._fixed_end, tzinfo=self._tz)
            + self._padding
        )
        return _NightWindow(start=start, end=end)

    def _sun_window(self, local_date: date) -> _NightWindow:
        assert self._observer is not None
        try:
            start = (
                sunset(self._observer, date=local_date, tzinfo=self._tz)
                - self._padding
            )
            end = (
                sunrise(
                    self._observer,
                    date=local_date + timedelta(days=1),
                    tzinfo=self._tz,
                )
                + self._padding
            )
            return _NightWindow(start=start, end=end)
        except ValueError:
            # Polar day/night: sun does not rise or set.
            return self._fixed_window(local_date)

    def _window_for_date(self, local_date: date) -> _NightWindow:
        cached = self._cache.get(local_date)
        if cached is not None:
            return cached

        if self._observer is not None:
            window = self._sun_window(local_date)
        else:
            window = self._fixed_window(local_date)

        self._cache[local_date] = window
        return window

    def _candidate_windows(self, now: datetime) -> list[_NightWindow]:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")

        local_date = now.astimezone(self._tz).date()
        # Wide range keeps DST and wrong-timezone configurations robust.
        return [
            self._window_for_date(local_date + timedelta(days=offset))
            for offset in _DATE_OFFSETS
        ]

    def is_active(self, now: datetime) -> bool:
        """True inside a night window (start inclusive, end exclusive)."""
        return any(window.start <= now < window.end for window in self._candidate_windows(now))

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
