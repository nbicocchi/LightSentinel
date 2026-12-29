import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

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
        schedule = NightSchedule(tz=ROME, start="20:00", end="06:00")

        def at(day, hour, minute):
            return datetime(2026, 1, day, hour, minute, tzinfo=ROME)

        self.assertFalse(schedule.is_active(at(15, 19, 59)))
        self.assertTrue(schedule.is_active(at(15, 20, 0)))
        self.assertTrue(schedule.is_active(at(15, 23, 59)))
        self.assertTrue(schedule.is_active(at(16, 2, 0)))
        self.assertTrue(schedule.is_active(at(16, 5, 59)))
        self.assertFalse(schedule.is_active(at(16, 6, 0)))
        self.assertFalse(schedule.is_active(at(16, 12, 0)))

    def test_next_transition(self):
        schedule = NightSchedule(tz=ROME, start="20:00", end="06:00")
        noon = datetime(2026, 1, 15, 12, 0, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(noon),
            datetime(2026, 1, 15, 20, 0, tzinfo=ROME),
        )
        night = datetime(2026, 1, 16, 2, 0, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(night),
            datetime(2026, 1, 16, 6, 0, tzinfo=ROME),
        )
        after_end = datetime(2026, 1, 16, 6, 0, tzinfo=ROME)
        self.assertEqual(
            schedule.next_transition(after_end),
            datetime(2026, 1, 16, 20, 0, tzinfo=ROME),
        )

    def test_same_day_window(self):
        schedule = NightSchedule(tz=ROME, start="10:00", end="14:00")

        def at(hour, minute):
            return datetime(2026, 1, 15, hour, minute, tzinfo=ROME)

        self.assertFalse(schedule.is_active(at(9, 59)))
        self.assertTrue(schedule.is_active(at(10, 0)))
        self.assertTrue(schedule.is_active(at(13, 59)))
        self.assertFalse(schedule.is_active(at(14, 0)))
        self.assertEqual(
            schedule.next_transition(at(12, 0)),
            datetime(2026, 1, 15, 14, 0, tzinfo=ROME),
        )

    def test_validation(self):
        with self.assertRaises(NightScheduleError):
            NightSchedule(tz=ROME, start="20:00", end="20:00")
        schedule = NightSchedule(tz=ROME, start="20:00", end="06:00")
        with self.assertRaises(ValueError):
            schedule.is_active(datetime(2026, 1, 15, 2, 0))


if __name__ == "__main__":
    unittest.main()
