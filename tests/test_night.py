import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from astral import Observer
from astral.sun import sunrise, sunset

from lightsentinel.night import NightSchedule, NightScheduleError, parse_hhmm


ROME = ZoneInfo("Europe/Rome")


class ParseHhmmTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_hhmm("20:00").hour, 20)
        self.assertEqual(parse_hhmm("06:05").minute, 5)
        self.assertEqual(parse_hhmm(" 0:00 ").hour, 0)

    def test_invalid(self):
        for bad in ("24:00", "20:60", "2000", "ab:cd", "-1:00", "12:3:4"):
            with self.subTest(bad=bad), self.assertRaises(NightScheduleError):
                parse_hhmm(bad)


class FixedNightScheduleTests(unittest.TestCase):
    def test_cross_midnight(self):
        schedule = NightSchedule(
            tz=ROME,
            fixed_start="20:00",
            fixed_end="06:00",
            padding_minutes=30,
        )

        def at(day, hour, minute):
            return datetime(2026, 1, day, hour, minute, tzinfo=ROME)

        self.assertFalse(schedule.is_active(at(15, 19, 29)))
        self.assertTrue(schedule.is_active(at(15, 19, 30)))
        self.assertTrue(schedule.is_active(at(15, 23, 59)))
        self.assertTrue(schedule.is_active(at(16, 2, 0)))
        self.assertTrue(schedule.is_active(at(16, 6, 29)))
        self.assertFalse(schedule.is_active(at(16, 6, 30)))
        self.assertFalse(schedule.is_active(at(16, 12, 0)))

    def test_next_transition(self):
        schedule = NightSchedule(
            tz=ROME,
            fixed_start="20:00",
            fixed_end="06:00",
            padding_minutes=30,
        )
        noon = datetime(2026, 1, 15, 12, 0, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(noon),
            datetime(2026, 1, 15, 19, 30, tzinfo=ROME),
        )
        night = datetime(2026, 1, 16, 2, 0, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(night),
            datetime(2026, 1, 16, 6, 30, tzinfo=ROME),
        )
        after_end = datetime(2026, 1, 16, 6, 30, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(after_end),
            datetime(2026, 1, 16, 19, 30, tzinfo=ROME),
        )

    def test_same_day_window(self):
        schedule = NightSchedule(
            tz=ROME,
            fixed_start="10:00",
            fixed_end="14:00",
            padding_minutes=15,
        )

        def at(hour, minute):
            return datetime(2026, 1, 15, hour, minute, tzinfo=ROME)

        self.assertFalse(schedule.is_active(at(9, 44)))
        self.assertTrue(schedule.is_active(at(9, 45)))
        self.assertTrue(schedule.is_active(at(14, 14)))
        self.assertFalse(schedule.is_active(at(14, 15)))
        self.assertEqual(
            schedule.next_transition(at(12, 0)),
            datetime(2026, 1, 15, 14, 15, tzinfo=ROME),
        )

    def test_zero_padding(self):
        schedule = NightSchedule(
            tz=ROME,
            fixed_start="20:00",
            fixed_end="06:00",
            padding_minutes=0,
        )
        self.assertFalse(schedule.is_active(datetime(2026, 1, 15, 19, 59, tzinfo=ROME)))
        self.assertTrue(schedule.is_active(datetime(2026, 1, 15, 20, 0, tzinfo=ROME)))
        self.assertFalse(schedule.is_active(datetime(2026, 1, 16, 6, 0, tzinfo=ROME)))

    def test_validation(self):
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, fixed_start="20:00", fixed_end="20:00")
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, padding_minutes=-1)
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, lat=45.0)
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, lat=91.0, lon=9.0)
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, lat=45.0, lon=181.0)


class SunNightScheduleTests(unittest.TestCase):
    LAT = 45.0
    LON = 9.0
    PADDING_MIN = 30

    def setUp(self):
        self.observer = Observer(latitude=self.LAT, longitude=self.LON)
        self.schedule = NightSchedule(
            tz=ROME,
            lat=self.LAT,
            lon=self.LON,
            fixed_start="20:00",
            fixed_end="06:00",
            padding_minutes=self.PADDING_MIN,
        )

    def _expected_window(self, day: date):
        start = sunset(self.observer, date=day, tzinfo=ROME) - timedelta(
            minutes=self.PADDING_MIN
        )
        end = sunrise(
            self.observer, date=day + timedelta(days=1), tzinfo=ROME
        ) + timedelta(minutes=self.PADDING_MIN)
        return start, end

    def test_winter_night(self):
        self.assertTrue(
            self.schedule.is_active(datetime(2026, 1, 15, 2, 0, tzinfo=ROME))
        )
        self.assertFalse(
            self.schedule.is_active(datetime(2026, 1, 15, 12, 0, tzinfo=ROME))
        )

    def test_sun_boundaries(self):
        day = date(2026, 1, 15)
        expected_start, expected_end = self._expected_window(day)
        noon = datetime(2026, 1, 15, 12, 0, tzinfo=ROME)

        self.assertEqual(self.schedule.next_transition(noon), expected_start)
        self.assertFalse(
            self.schedule.is_active(expected_start - timedelta(seconds=1))
        )
        self.assertTrue(self.schedule.is_active(expected_start))
        self.assertTrue(self.schedule.is_active(expected_end - timedelta(seconds=1)))
        self.assertFalse(self.schedule.is_active(expected_end))
        self.assertEqual(
            self.schedule.next_transition(expected_start + timedelta(hours=1)),
            expected_end,
        )
        next_start, _ = self._expected_window(date(2026, 1, 16))
        self.assertEqual(self.schedule.next_transition(expected_end), next_start)

    def test_summer_window(self):
        day = date(2026, 7, 15)
        expected_start, expected_end = self._expected_window(day)
        self.assertFalse(
            self.schedule.is_active(datetime(2026, 7, 15, 12, 0, tzinfo=ROME))
        )
        self.assertTrue(
            self.schedule.is_active(datetime(2026, 7, 16, 1, 0, tzinfo=ROME))
        )
        self.assertEqual(
            self.schedule.next_transition(datetime(2026, 7, 15, 12, 0, tzinfo=ROME)),
            expected_start,
        )
        self.assertEqual(
            self.schedule.next_transition(datetime(2026, 7, 16, 1, 0, tzinfo=ROME)),
            expected_end,
        )

    def test_tz_mismatch(self):
        schedule_utc = NightSchedule(
            tz=ZoneInfo("UTC"),
            lat=self.LAT,
            lon=self.LON,
            padding_minutes=self.PADDING_MIN,
        )
        # 02:00 Rome (CET) = 01:00 UTC.
        utc = ZoneInfo("UTC")
        self.assertTrue(
            schedule_utc.is_active(datetime(2026, 1, 15, 1, 0, tzinfo=utc))
        )
        self.assertFalse(
            schedule_utc.is_active(datetime(2026, 1, 15, 12, 0, tzinfo=utc))
        )

    def test_polar_fallback(self):
        oslo = ZoneInfo("Europe/Oslo")
        schedule = NightSchedule(
            tz=oslo,
            lat=78.0,
            lon=15.0,
            fixed_start="22:00",
            fixed_end="04:00",
            padding_minutes=0,
        )
        # June 21 at 78N: midnight sun, fallback to fixed window.
        self.assertTrue(schedule.is_active(datetime(2026, 6, 21, 23, 0, tzinfo=oslo)))
        self.assertFalse(
            schedule.is_active(datetime(2026, 6, 21, 12, 0, tzinfo=oslo))
        )

    def test_naive_datetime(self):
        with self.assertRaises(ValueError):
            self.schedule.is_active(datetime(2026, 1, 15, 2, 0))


if __name__ == "__main__":
    unittest.main()
