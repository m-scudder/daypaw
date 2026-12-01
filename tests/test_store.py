import sqlite3
import tempfile
import unittest
from pathlib import Path

from daypaw.store import Store
from daypaw.tracker import Tracker
from tests.fakes import UTC, sample, ts

T0 = ts(2026, 3, 2, 12)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = Path(self.dir.name) / "test.db"

    def tearDown(self):
        self.dir.cleanup()

    def test_every_tick_is_committed_and_visible_to_another_connection(self):
        store = Store(self.db)
        tr = Tracker(store, tz=UTC)
        tr.observe(sample(T0))
        tr.observe(sample(T0 + 5))
        # Simulate a crash: read with a separate connection without closing the first.
        other = sqlite3.connect(self.db)
        got = other.execute("SELECT start_utc, end_utc, app FROM sessions").fetchall()
        self.assertEqual(got, [("2026-03-02T12:00:00Z", "2026-03-02T12:00:05Z", "Editor")])
        other.close()
        store.close()

    def test_wal_mode(self):
        store = Store(self.db)
        mode = store.conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")
        store.close()

    def test_schema_rejects_bad_state_and_negative_duration(self):
        store = Store(self.db)
        with self.assertRaises(sqlite3.IntegrityError):
            store.open_session(T0, T0, "a", "b", "sleeping")
        with self.assertRaises(sqlite3.IntegrityError):
            store.open_session(T0 + 10, T0, "a", "b", "active")
        store.close()

    def test_failed_transaction_rolls_back(self):
        store = Store(self.db)
        with self.assertRaises(RuntimeError):
            with store.transaction():
                store.open_session(T0, T0 + 5, "a", "b", "active")
                raise RuntimeError("boom")
        self.assertEqual(store.count(), 0)
        store.close()

    def test_sessions_between_returns_overlaps_only(self):
        store = Store(self.db)
        store.open_session(T0, T0 + 10, "a", "", "active")
        store.open_session(T0 + 20, T0 + 30, "b", "", "active")
        self.assertEqual([s.app for s in store.sessions_between(T0 + 5, T0 + 21)], ["a", "b"])
        self.assertEqual([s.app for s in store.sessions_between(T0 + 10, T0 + 20)], [])
        store.close()

    def test_reopen_existing_database(self):
        Store(self.db).close()
        store = Store(self.db)
        self.assertEqual(store.count(), 0)
        store.close()


if __name__ == "__main__":
    unittest.main()
