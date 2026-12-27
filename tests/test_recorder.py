import json
import tempfile
import unittest
from pathlib import Path

from daypaw.adapters.base import NO_ACCESSIBILITY, AdapterError
from daypaw.config import ConfigWatcher
from daypaw.models import IDLE
from daypaw.recorder import ADAPTER_ERROR, CONFIG_ERROR, EXCLUDED, PAUSED, RECORDED, Recorder
from daypaw.store import Store
from tests.fakes import UTC, FakeClock, ScriptedAdapter, rows, sample, ts

T0 = ts(2026, 3, 2, 14)


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.config_path = self.root / "config.json"
        self.config_path.write_text(json.dumps({
            "excluded_apps": ["Vault"],
            "excluded_title_keywords": ["salary"],
        }))
        self.db_path = self.root / "daypaw.db"
        self.store = Store(self.db_path)
        self.clock = FakeClock(T0)
        self.messages = []

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def make(self, adapter):
        return Recorder(adapter, self.store, ConfigWatcher(self.config_path), self.root / "pause",
                        status_path=self.root / "status.json", clock=self.clock, tz=UTC,
                        log=self.messages.append)

    def test_private_details_never_reach_the_database(self):
        r = self.make(ScriptedAdapter([("Terminal", "site — run MY_KEY\\=tops3cret PATH=/x — 80×24", 0),
                                       ("Google Chrome", "Gift ideas - Google Chrome (Incognito)", 0)]))
        for _ in range(2):
            self.assertEqual(r.tick(), RECORDED)
            self.clock.advance(5)
        self.assertEqual([x[3] for x in rows(self.store)], ["site — run — 80×24", "Private window"])

    def test_activities_logged_counts_only_new_active_sessions(self):
        seq = [("Editor", "a", 0, 1), ("Editor", "a", 0, 1), ("Editor", "b", 0, 2), ("Vault", "x", 0, 2),
               ("Editor", "b", 0, 3), ("Editor", "b", 400, 3), ("Mail", "c", 0, 4)]

        class Adapter:
            lock_apps = frozenset()

            def sample(self, t):
                return sample(t, app=self.now[0], title=self.now[1], idle=self.now[2])

        adapter = Adapter()
        rec = self.make(adapter)
        for *adapter.now, expected in seq:
            rec.tick()
            self.clock.advance(5)
            status = json.loads((self.root / "status.json").read_text())
            self.assertEqual(status["activities_logged"], expected, adapter.now)

    def test_working_since_restarts_after_a_five_minute_break(self):
        # (minutes from start, app, idle seconds) -> minutes at which the stretch began
        seq = [(0, "Editor", 0, 0), (4, "Vault", 0, 0), (8, "Editor", 0, 0), (12, "Editor", 239, 0),
               (12, "Editor", 0, 0), (17, "Editor", 295, 0), (18, "Editor", 360, 0), (19, "Editor", 0, 19),
               (23, "Editor", 0, 19), (60, "Editor", 0, 60)]

        class Adapter:
            lock_apps = frozenset()

            def sample(self, t):
                return sample(t, app=self.app, title="a", idle=self.idle)

        adapter = Adapter()
        rec = self.make(adapter)
        for minute, adapter.app, adapter.idle, began in seq:
            self.clock.t = T0 + minute * 60
            rec.tick()
            status = json.loads((self.root / "status.json").read_text())
            self.assertEqual((status["working_since"] - T0) / 60, began, (minute, adapter.idle))
            self.assertEqual(status["state"], None if adapter.app == "Vault" else
                             "idle" if adapter.idle >= 300 else "active")
        self.assertNotIn("Vault", json.dumps(status))

    def test_title_gaps_are_counted_per_app_without_titles(self):
        from daypaw.models import Sample

        class GapAdapter:
            lock_apps = frozenset()
            seq = [("Slack", "", "no-title"), ("Slack", "", "no-title"), ("Slack", "general", ""),
                   ("Finder", "", "no-window"), ("Code", "main.py", "")]

            def sample(self, t):
                app, title, why = self.seq.pop(0)
                return Sample(ts=t, app=app, title=title, idle_seconds=0, title_gap=why)

        rec = self.make(GapAdapter())
        for _ in range(5):
            rec.tick()
            self.clock.advance(5)
        status = json.loads((self.root / "status.json").read_text())
        self.assertEqual((status["titles_seen"], status["titles_missing"]), (5, 3))
        gaps = {g["app"]: (g["missing_pct"], g["reason"]) for g in status["title_gaps"]}
        self.assertEqual(gaps, {"Slack": (67, "no-title"), "Finder": (100, "no-window")})
        self.assertNotIn("general", json.dumps(status))
        self.assertNotIn("main.py", json.dumps(status))

    def ticks(self, rec, n):
        out = []
        for _ in range(n):
            out.append(rec.tick())
            self.clock.advance(5)
        return out

    def test_records_normal_activity(self):
        rec = self.make(ScriptedAdapter())
        self.assertEqual(self.ticks(rec, 3), [RECORDED] * 3)
        self.assertEqual(rows(self.store), [(T0, T0 + 10, "Editor", "notes.txt", "active")])

    def test_pause_file_records_nothing(self):
        rec = self.make(ScriptedAdapter())
        self.ticks(rec, 3)
        (self.root / "pause").touch()
        self.assertEqual(self.ticks(rec, 4), [PAUSED] * 4)
        (self.root / "pause").unlink()
        self.ticks(rec, 3)
        r = rows(self.store)
        self.assertEqual([(s, e) for s, e, *_ in r], [(T0, T0 + 10), (T0 + 35, T0 + 45)])
        self.assertEqual(sum(1 for m in self.messages if m.startswith("Paused")), 1)

    def test_excluded_app_and_keyword_never_reach_disk_or_logs(self):
        adapter = ScriptedAdapter([
            ("Editor", "notes.txt", 0),
            ("Vault", "Passwords — TOPSECRET", 0),
            ("vault", "Passwords — TOPSECRET", 0),
            ("Browser", "Q3 Salary review TOPSECRET", 0),
            ("Editor", "notes.txt", 0),
        ])
        rec = self.make(adapter)
        self.assertEqual(self.ticks(rec, 5), [RECORDED, EXCLUDED, EXCLUDED, EXCLUDED, RECORDED])
        self.store.conn.execute("PRAGMA wal_checkpoint(FULL)")
        blob = b"".join(p.read_bytes() for p in self.root.iterdir() if p.is_file())
        self.assertNotIn(b"TOPSECRET", blob)
        self.assertNotIn(b"Vault", blob.replace(b'"Vault"', b""))  # only in config.json
        self.assertFalse(any("TOPSECRET" in m for m in self.messages))

    def test_invalid_config_records_nothing(self):
        self.config_path.write_text("{oops")
        rec = self.make(ScriptedAdapter())
        self.assertEqual(self.ticks(rec, 3), [CONFIG_ERROR] * 3)
        self.assertEqual(rows(self.store), [])
        self.assertEqual(len([m for m in self.messages if "config.json" in m]), 1)

    def test_adapter_failure_skips_tick_and_long_outage_becomes_gap(self):
        adapter = ScriptedAdapter([("Editor", "a", 0)] * 2 + [AdapterError("x")] * 8 + [("Editor", "a", 0)] * 2)
        rec = self.make(adapter)
        results = self.ticks(rec, 12)
        self.assertEqual(results.count(ADAPTER_ERROR), 8)
        r = rows(self.store)
        self.assertEqual(len(r), 2)  # 40s outage > 30s gap threshold
        self.assertEqual(sum(e - s for s, e, *_ in r), 10)

    def test_permission_problem_logged_once_without_titles(self):
        adapter = ScriptedAdapter([("Editor", "", 0)] * 4, problems=[NO_ACCESSIBILITY])
        rec = self.make(adapter)
        self.ticks(rec, 4)
        perm = [m for m in self.messages if "Accessibility" in m]
        self.assertEqual(len(perm), 1)
        status = json.loads((self.root / "status.json").read_text())
        self.assertEqual(status["problems"], [NO_ACCESSIBILITY])
        self.assertNotIn("Editor", (self.root / "status.json").read_text())

    def test_idle_while_recording(self):
        adapter = ScriptedAdapter([("Editor", "a", 0), ("Editor", "a", 0), ("Editor", "a", 900)])
        rec = self.make(adapter)
        self.ticks(rec, 3)
        self.assertEqual(rows(self.store)[-1][4], IDLE)


if __name__ == "__main__":
    unittest.main()
