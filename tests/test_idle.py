import unittest

from daypaw.models import ACTIVE, IDLE
from tests.fakes import new_tracker, rows, sample, ts

T0 = ts(2026, 3, 2, 10, 0, 0)


def run_ticks(tr, start, count, idle_start_index=None, app="Editor", title="doc"):
    """Ticks every 5s; input stops at tick `idle_start_index` (idle counter starts growing)."""
    for i in range(count):
        t = start + 5 * i
        idle = 0.0 if idle_start_index is None or i < idle_start_index else float(5 * (i - idle_start_index))
        tr.observe(sample(t, app=app, title=title, idle=idle))
    return start + 5 * (count - 1)


class IdleTests(unittest.TestCase):
    def test_under_five_minutes_stays_active(self):
        store, tr = new_tracker()
        # 299s without input is still active.
        for i in range(61):
            tr.observe(sample(T0 + 5 * i, idle=min(299.0, 5.0 * i)))
        self.assertEqual({r[4] for r in rows(store)}, {ACTIVE})

    def test_exactly_five_minutes_is_idle(self):
        store, tr = new_tracker()
        tr.observe(sample(T0, idle=0))
        tr.observe(sample(T0 + 5, idle=300))
        self.assertEqual(rows(store)[-1][4], IDLE)

    def test_idle_is_backdated_to_last_input(self):
        store, tr = new_tracker()
        # Input for the first 60s, then none: idle counter = t - (T0+60).
        last = T0
        for i in range(0, 120):
            t = T0 + 5 * i
            idle = max(0, t - (T0 + 60))
            tr.observe(sample(t, idle=float(idle)))
            last = t
        r = rows(store)
        self.assertEqual(r[0], (T0, T0 + 60, "Editor", "notes.txt", ACTIVE))
        self.assertEqual(r[1], (T0 + 60, last, "", "", IDLE))

    def test_idle_rows_store_no_app_or_title(self):
        store, tr = new_tracker()
        tr.observe(sample(T0, app="Secret", title="private", idle=400))
        tr.observe(sample(T0 + 5, app="Secret", title="private", idle=405))
        self.assertEqual(rows(store), [(T0, T0 + 5, "", "", IDLE)])

    def test_return_from_idle_starts_active_session(self):
        store, tr = new_tracker()
        tr.observe(sample(T0, idle=0))
        tr.observe(sample(T0 + 5, idle=0))
        tr.observe(sample(T0 + 10, idle=600))  # long idle detected
        tr.observe(sample(T0 + 15, idle=605))
        tr.observe(sample(T0 + 20, idle=1))  # user is back
        tr.observe(sample(T0 + 25, idle=0))
        states = [(r[4], r[0], r[1]) for r in rows(store)]
        # The whole first stretch had no input for 600s, so it all becomes idle.
        self.assertEqual(states[0], (IDLE, T0, T0 + 20))
        self.assertEqual(states[1], (ACTIVE, T0 + 20, T0 + 25))

    def test_backdate_never_reaches_into_an_earlier_session(self):
        store, tr = new_tracker()
        tr.observe(sample(T0, title="a"))
        tr.observe(sample(T0 + 5, title="a"))
        tr.observe(sample(T0 + 10, title="b"))  # title changed without input (e.g. a timer)
        tr.observe(sample(T0 + 15, title="b", idle=400))
        r = rows(store)
        self.assertEqual(r[0], (T0, T0 + 10, "Editor", "a", ACTIVE))
        self.assertEqual(r[1], (T0 + 10, T0 + 15, "", "", IDLE))

    def test_lock_screen_app_counts_as_idle(self):
        store, tr = new_tracker(lock_apps=["loginwindow"])
        tr.observe(sample(T0, app="loginwindow", title="", idle=2))
        tr.observe(sample(T0 + 5, app="loginwindow", title="", idle=7))
        self.assertEqual(rows(store), [(T0, T0 + 5, "", "", IDLE)])

    def test_idle_after_gap_is_not_backdated_into_the_gap(self):
        store, tr = new_tracker()
        tr.observe(sample(T0))
        tr.observe(sample(T0 + 5))
        # Machine slept for an hour, wakes with a large idle counter.
        tr.observe(sample(T0 + 3605, idle=3600))
        tr.observe(sample(T0 + 3610, idle=3605))
        r = rows(store)
        self.assertEqual(r[0], (T0, T0 + 5, "Editor", "notes.txt", ACTIVE))
        self.assertEqual(r[1], (T0 + 3605, T0 + 3610, "", "", IDLE))


if __name__ == "__main__":
    unittest.main()
