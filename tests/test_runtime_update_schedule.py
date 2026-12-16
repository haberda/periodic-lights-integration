"""Run with: python -m unittest discover -s tests -p 'test_runtime*.py'."""
import unittest
from datetime import datetime, timedelta, timezone

from runtime_support import load_runtime


class UpdateScheduleTests(unittest.TestCase):
    def setUp(self):
        self.schedule = load_runtime().package.update_schedule

    def test_offsets_are_stable_and_within_the_interval(self):
        offset = self.schedule.update_offset("01J9ZX5ABCDEF", 300)
        self.assertEqual(offset, self.schedule.update_offset("01J9ZX5ABCDEF", 300))
        self.assertTrue(0 <= offset < 300)
        self.assertNotEqual(offset, self.schedule.update_offset("01J9ZX5ABCDEG", 300))
        # The same fraction of a different interval.
        self.assertAlmostEqual(self.schedule.update_offset("01J9ZX5ABCDEF", 60), offset / 5)

    def test_next_time_is_strictly_after_and_on_the_grid(self):
        interval = 300
        offset = self.schedule.update_offset("entry", interval)
        start = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)
        first = self.schedule.next_update_time(start, "entry", interval)
        self.assertTrue(start < first <= start + timedelta(seconds=interval))
        slots = (first.timestamp() - offset) / interval
        self.assertAlmostEqual(slots, round(slots), places=6)
        # From exactly an update time, the next one is a full interval later.
        self.assertEqual(self.schedule.next_update_time(first, "entry", interval) - first,
                         timedelta(seconds=interval))


if __name__ == "__main__":
    unittest.main()
