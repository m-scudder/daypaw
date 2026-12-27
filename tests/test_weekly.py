"""The weekly recap (synthetic data)."""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from daypaw.config import parse_config
from daypaw.gitwork import Commit, RepoDay
from daypaw.obsidian import FINAL, IN_PROGRESS, NEEDS_SUMMARY
from daypaw.store import Store
from daypaw.summary import for_terminal
from daypaw.weekly import _split, export_week, export_weeks, monday, plan_week, week_label, week_name
from tests.fakes import UTC, ts

MON = date(2026, 3, 2)
NEXT = MON + timedelta(days=7)


def at(day, hour=9, minute=0):
    return ts(2026, 3, day, hour, minute)


class WeekTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.cfg = parse_config({"obsidian": {"vault": str(self.home / "Vault"), "folder": "Daily"}})
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        for day, minutes, app, title in [(2, 60, "Code", "a.ts — shop"), (2, 30, "Figma", "Harbor Cafe - Menu"),
                                         (3, 90, "Code", "a.ts — shop"), (5, 40, "Zoom", "Harbor Cafe review call"),
                                         (8, 30, "Code", "b.ts — admin"), (9, 30, "Editor", "Next week plan")]:
            start = at(day, 9 if app != "Figma" else 14)
            self.store.open_session(start, start + minutes * 60, app, title, "active")
        self.repos = [
            RepoDay("/x/shop", "shop", "acme/shop", commits=[
                Commit(at(2, 9, 30), "a1", "feat: add refund export to CSV", "main", [("a.py", 9, 1)]),
                Commit(at(3, 9, 30), "a2", "fix: total wrong for two items", "main", [("a.py", 9, 1)])]),
            RepoDay("/x/admin", "admin", "acme/admin", uncommitted=[(" M", "src/roles/RoleEditor.tsx", 5, 1)],
                    uncommitted_total=1)]
        patch = mock.patch("daypaw.gitwork.collect", side_effect=self.collect)
        patch.start()
        self.addCleanup(patch.stop)

    def collect(self, settings, lo, hi, segments, **kw):
        self.asked = (lo, hi, kw["with_uncommitted"])
        return self.repos

    def path(self, name="2026-W10"):
        return self.home / "Vault" / "Daily" / "Weekly" / f"{name}.md"

    def export(self, today=NEXT, **kw):
        return export_week(self.store, self.cfg, MON, today, tz=UTC, home=self.home, **kw)

    def test_week_names(self):
        self.assertEqual(monday(date(2026, 3, 8)), MON)
        self.assertEqual((week_name(MON), week_label(MON)), ("2026-W10", "2–8 March 2026"))
        self.assertEqual((week_name(date(2026, 12, 28)), week_label(date(2026, 12, 28))),
                         ("2026-W53", "28 December 2026–3 January 2027"))

    def test_the_week_adds_up_days_and_groups_clients(self):
        out = for_terminal(plan_week(self.store, self.cfg, MON, tz=UTC).render())
        self.assertEqual(self.asked, (at(2, 0), at(9, 0), True))
        self.assertIn("**Finished**\n- **shop** (2h 30m): Add refund export to CSV; fix: total wrong for two items\n", out)
        self.assertIn("**Still open**\n- **admin** (30m): Uncommitted changes in 1 file, around role editor\n", out)
        self.assertIn("- **Harbor Cafe** (1h 10m): review call, Menu\n", out)
        self.assertIn("**Time:** 4h 10m active over 4 days. Most on shop (2h 30m)", out)
        self.assertNotIn("Next week", out)

    def test_a_busy_project_gets_several_checked_sentences(self):
        words = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu".split()
        self.repos[0].commits = [Commit(at(2), f"c{i}", f"feat: add the {w} screen", "main", []) for i, w in enumerate(words)]
        plan = plan_week(self.store, self.cfg, MON, tz=UTC)
        self.assertEqual([len(p.messages) for p in plan.done], [4, 4, 4])
        out = plan.render(plan.check("1: Added the alpha, beta, gamma and delta screens\n2: Added 9 other screens"))
        self.assertIn("- **shop** (2h 30m)\n  - Added the alpha, beta, gamma and delta screens\n  - Add the epsilon screen; ", out)
        self.assertEqual(out.count("**shop**"), 1)

    def test_very_long_weeks_say_what_is_left_out(self):
        self.assertEqual([len(g) for g in _split(list(range(50)))], [5, 5, 5, 5])
        self.repos[0].commits = [Commit(at(2), f"c{i}", f"feat: add part {i}", "main", []) for i in range(23)]
        self.assertIn("  - 3 more commits\n", plan_week(self.store, self.cfg, MON, tz=UTC).render())

    def test_note_links_days_and_keeps_my_notes(self):
        self.assertEqual(self.export(today=date(2026, 3, 5)), IN_PROGRESS)
        self.assertIn("before the week ended", self.path().read_text())
        self.path().write_text(self.path().read_text() + "Good week.\n")
        self.assertEqual(self.export(), FINAL)
        text = self.path().read_text()
        self.assertIn("- [[2026-03-02]] Monday, 1h 30m: shop and Harbor Cafe - Menu\n", text)
        self.assertIn("Good week.", text)
        self.assertNotIn("before the week ended", text)
        self.assertIsNone(self.export())  # final notes are left alone

    def test_model_failure_is_retried_then_final(self):
        def broken(prompt, system):
            raise ConnectionRefusedError("no")
        self.assertEqual(self.export(summarizer=broken), NEEDS_SUMMARY)
        self.assertIn("Add refund export to CSV", self.path().read_text())
        self.assertEqual(self.export(today=NEXT + timedelta(days=3), summarizer=broken), FINAL)

    def test_scheduled_run_writes_only_weeks_that_are_over(self):
        res = export_weeks(self.store, self.cfg, date(2026, 3, 11), tz=UTC, home=self.home)
        self.assertEqual(res, {MON - timedelta(days=7): None, MON: FINAL})
        self.assertFalse(self.path("2026-W11").exists())

    def test_someone_elses_file_is_left_alone(self):
        self.path().parent.mkdir(parents=True)
        self.path().write_text("mine")
        self.assertIsNone(self.export(force=True))
        self.assertEqual(self.path().read_text(), "mine")


if __name__ == "__main__":
    unittest.main()
