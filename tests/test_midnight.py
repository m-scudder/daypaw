import unittest
from datetime import date

from daypaw import timeutil
from daypaw.config import Config
from daypaw.models import ACTIVE, IDLE
from daypaw.report import build_day_report
from tests.fakes import KOLKATA, NEW_YORK, UTC, new_tracker, rows, sample, ts


class MidnightTests(unittest.TestCase):
    def _cross(self, tz):
        store, tr = new_tracker(tz=tz)
        start = ts(2026, 3, 2, 23, 59, 0, tz=tz)
        for i in range(25):  # 23:59:00 .. 00:01:00 local
            tr.observe(sample(start + 5 * i))
        return store, start

    def test_session_is_split_at_local_midnight(self):
        for tz in (UTC, NEW_YORK, KOLKATA):
            with self.subTest(tz=str(tz)):
                store, start = self._cross(tz)
                midnight = ts(2026, 3, 3, 0, 0, 0, tz=tz)
                r = rows(store)
                self.assertEqual(r, [(start, midnight, "Editor", "notes.txt", ACTIVE),
                                     (midnight, start + 120, "Editor", "notes.txt", ACTIVE)])

    def test_stored_values_are_utc_iso(self):
        store, _ = self._cross(KOLKATA)
        raw = store.conn.execute("SELECT start_utc FROM sessions ORDER BY id").fetchall()
        # Midnight in Kolkata (UTC+5:30) is 18:30 UTC the previous day.
        self.assertEqual(raw[1][0], "2026-03-02T18:30:00Z")

    def test_report_assigns_each_half_to_its_own_day(self):
        store, _ = self._cross(NEW_YORK)
        cfg = Config()
        d1 = build_day_report(store, cfg, date(2026, 3, 2), NEW_YORK)
        d2 = build_day_report(store, cfg, date(2026, 3, 3), NEW_YORK)
        self.assertEqual((d1.active_seconds, d2.active_seconds), (60, 60))

    def test_sample_exactly_at_midnight(self):
        store, tr = new_tracker(tz=UTC)
        midnight = ts(2026, 3, 3)
        tr.observe(sample(midnight - 5))
        tr.observe(sample(midnight))
        tr.observe(sample(midnight + 5))
        self.assertEqual(rows(store), [(midnight - 5, midnight, "Editor", "notes.txt", ACTIVE),
                                       (midnight, midnight + 5, "Editor", "notes.txt", ACTIVE)])

    def test_backdated_idle_crossing_midnight_is_split(self):
        store, tr = new_tracker(tz=UTC)
        midnight = ts(2026, 3, 3)
        last_input = midnight - 120  # 23:58
        t = last_input - 10
        while t <= midnight + 300:
            tr.observe(sample(t, idle=float(max(0, t - last_input))))
            t += 5
        idle_rows = [r for r in rows(store) if r[4] == IDLE]
        self.assertEqual(idle_rows[0][:2], (last_input, midnight))
        self.assertEqual(idle_rows[1][0], midnight)
        for s, e, *_ in rows(store):
            self.assertEqual(timeutil.local_date(s, UTC), timeutil.local_date(max(s, e - 1), UTC))

    def test_dst_days_have_23_and_25_hours(self):
        spring = timeutil.day_bounds(date(2026, 3, 8), NEW_YORK)
        fall = timeutil.day_bounds(date(2026, 11, 1), NEW_YORK)
        self.assertEqual(spring[1] - spring[0], 23 * 3600)
        self.assertEqual(fall[1] - fall[0], 25 * 3600)

    def test_split_across_dst_midnight_uses_correct_offset(self):
        store, tr = new_tracker(tz=NEW_YORK)
        start = ts(2026, 3, 7, 23, 59, 30, tz=NEW_YORK)  # night before spring-forward
        for i in range(13):
            tr.observe(sample(start + 5 * i))
        midnight = ts(2026, 3, 8, 0, 0, 0, tz=NEW_YORK)
        self.assertEqual(rows(store)[0][1], midnight)
        self.assertEqual(timeutil.to_iso(midnight), "2026-03-08T05:00:00Z")


if __name__ == "__main__":
    unittest.main()
