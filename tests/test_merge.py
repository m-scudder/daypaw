import unittest

from daypaw.models import ACTIVE
from tests.fakes import feed, new_tracker, rows, sample, ts

T0 = ts(2026, 3, 2, 10, 0, 0)


class SessionMergingTests(unittest.TestCase):
    def test_unchanged_samples_extend_one_session(self):
        store, tr = new_tracker()
        last = feed(tr, T0, 60)
        self.assertEqual(rows(store), [(T0, last, "Editor", "notes.txt", ACTIVE)])
        self.assertEqual(last - T0, 60)

    def test_title_change_starts_new_contiguous_session(self):
        store, tr = new_tracker()
        feed(tr, T0, 20, title="a.txt")
        feed(tr, T0 + 25, 20, title="b.txt")
        r = rows(store)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[0], (T0, T0 + 25, "Editor", "a.txt", ACTIVE))
        self.assertEqual(r[1], (T0 + 25, T0 + 45, "Editor", "b.txt", ACTIVE))

    def test_app_change_starts_new_session(self):
        store, tr = new_tracker()
        feed(tr, T0, 10, app="Browser", title="Docs")
        feed(tr, T0 + 15, 10, app="Terminal", title="zsh")
        self.assertEqual([x[2] for x in rows(store)], ["Browser", "Terminal"])

    def test_switching_back_creates_a_third_row(self):
        store, tr = new_tracker()
        feed(tr, T0, 10, title="a")
        feed(tr, T0 + 15, 10, title="b")
        feed(tr, T0 + 30, 10, title="a")
        self.assertEqual([x[3] for x in rows(store)], ["a", "b", "a"])

    def test_total_equals_wall_time_without_gaps(self):
        store, tr = new_tracker()
        feed(tr, T0, 100, title="a")
        last = feed(tr, T0 + 105, 100, title="b")
        total = sum(e - s for s, e, *_ in rows(store))
        self.assertEqual(total, last - T0)

    def test_duplicate_timestamp_is_harmless(self):
        store, tr = new_tracker()
        tr.observe(sample(T0))
        tr.observe(sample(T0 + 5))
        tr.observe(sample(T0 + 5))
        self.assertEqual(rows(store), [(T0, T0 + 5, "Editor", "notes.txt", ACTIVE)])

    def test_new_tracker_after_restart_does_not_extend_old_row(self):
        store, tr = new_tracker()
        feed(tr, T0, 20)
        from daypaw.tracker import Tracker

        tr2 = Tracker(store, tz=tr.tz)
        feed(tr2, T0 + 300, 20)
        r = rows(store)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[0][1], T0 + 20)
        self.assertEqual(r[1][0], T0 + 300)

    def test_single_sample_then_interrupt_leaves_no_zero_length_row(self):
        store, tr = new_tracker()
        tr.observe(sample(T0))
        tr.interrupt()
        self.assertEqual(rows(store), [])


if __name__ == "__main__":
    unittest.main()
