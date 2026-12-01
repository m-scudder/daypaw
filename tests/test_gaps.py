import unittest

from daypaw.models import ACTIVE
from tests.fakes import feed, new_tracker, rows, sample, ts

T0 = ts(2026, 3, 2, 9, 0, 0)


class GapTests(unittest.TestCase):
    def test_sleep_gap_is_not_counted(self):
        store, tr = new_tracker()
        end1 = feed(tr, T0, 60)
        wake = end1 + 2 * 3600  # two hours asleep
        end2 = feed(tr, wake, 60)
        r = rows(store)
        self.assertEqual(r, [(T0, end1, "Editor", "notes.txt", ACTIVE),
                             (wake, end2, "Editor", "notes.txt", ACTIVE)])
        self.assertEqual(sum(e - s for s, e, *_ in r), 120)

    def test_gap_threshold_is_thirty_seconds(self):
        store, tr = new_tracker()
        tr.observe(sample(T0))
        tr.observe(sample(T0 + 30))  # exactly 30s: still continuous
        tr.observe(sample(T0 + 61))  # 31s: gap
        r = rows(store)
        self.assertEqual(r[0], (T0, T0 + 30, "Editor", "notes.txt", ACTIVE))
        self.assertEqual(r[1][:2], (T0 + 61, T0 + 61))  # new session, no time counted yet
        tr.observe(sample(T0 + 66))
        self.assertEqual(rows(store)[1], (T0 + 61, T0 + 66, "Editor", "notes.txt", ACTIVE))

    def test_shutdown_then_restart_counts_nothing_in_between(self):
        store, tr = new_tracker()
        end1 = feed(tr, T0, 30)
        tr.interrupt()  # shutdown
        from daypaw.tracker import Tracker

        tr2 = Tracker(store, tz=tr.tz)  # fresh process after boot
        boot = end1 + 8 * 3600
        feed(tr2, boot, 30)
        self.assertEqual(sum(e - s for s, e, *_ in rows(store)), 60)

    def test_clock_going_backwards_is_treated_as_gap(self):
        store, tr = new_tracker()
        feed(tr, T0, 20)
        feed(tr, T0 - 600, 20)
        r = rows(store)
        self.assertEqual(len(r), 2)
        self.assertTrue(all(e >= s for s, e, *_ in r))
        self.assertEqual(sum(e - s for s, e, *_ in r), 40)

    def test_gap_with_app_change_ends_old_session_at_last_sample(self):
        store, tr = new_tracker()
        end1 = feed(tr, T0, 20, app="A")
        feed(tr, end1 + 600, 20, app="B")
        self.assertEqual(rows(store)[0][1], end1)


if __name__ == "__main__":
    unittest.main()
