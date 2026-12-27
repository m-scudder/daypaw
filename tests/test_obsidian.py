import json
import plistlib
import tempfile
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

from daypaw.config import parse_config
from daypaw.obsidian import (FINAL, IN_PROGRESS, MY_NOTES, NEEDS_SUMMARY, VaultError,
                             export_day, export_days, md, sync_problem)
from daypaw.gitwork import Commit, RepoDay
from daypaw.service import EXPORT_LABEL, build_export_plist
from daypaw.store import Store
from tests.fakes import UTC, ts

DAY = date(2026, 3, 2)
TODAY = date(2026, 3, 3)


def store_with_days():
    s = Store(":memory:")
    for d in (DAY, TODAY):
        base = ts(d.year, d.month, d.day, 9, 0, 0)
        s.open_session(base, base + 1800, "Editor", "notes.md — Project #1 [draft] | v2", "active")
        s.open_session(base + 1800, base + 2400, "Browser", "Docs", "active")
    return s


class ObsidianTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.vault = self.home / "Vault"
        self.cfg = parse_config({"obsidian": {"vault": str(self.vault), "folder": "Daily"}})
        self.store = store_with_days()
        self.calls = []

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def summarizer(self, prompt, system):
        self.calls.append(prompt)
        return "fake-model", "1: Added an export for refunds."

    def with_commit(self):
        """A commit in the day's repository, so there is something for the model to reword."""
        c = Commit(ts(2026, 3, 2, 9, 5), "a1", "feat: add an export for refunds", "main", [("a.py", 9, 1)])
        patch = mock.patch("daypaw.gitwork.for_report",
                           lambda *a, **k: [RepoDay("/x/shop-api", "shop-api", "acme/shop-api", commits=[c])])
        patch.start()
        self.addCleanup(patch.stop)

    def note(self, day):
        return (self.vault / "Daily" / f"{day.isoformat()}.md").read_text(encoding="utf-8")

    def export(self, day, **kw):
        kw.setdefault("summarizer", self.summarizer)
        kw.setdefault("in_progress", False)
        return export_day(self.store, self.cfg, day, tz=UTC, home=self.home, **kw)

    def test_final_note_has_summary_tables_and_frontmatter(self):
        self.with_commit()
        self.assertEqual(self.export(DAY), FINAL)
        text = self.note(DAY)
        self.assertTrue(text.startswith("---\ndate: 2026-03-02\n"))
        self.assertIn("daypaw_status: final", text)
        self.assertIn("active_minutes: 40", text)
        self.assertIn("- **shop-api**: Added an export for refunds\n", text)
        self.assertIn("*Written by fake-model on this Mac.*", text)
        self.assertIn("**Apps:** Editor 30m · Browser 10m", text)
        self.assertIn("> **Timeline**", text)
        self.assertIn("> [!info]- Timeline", text)
        self.assertIn(MY_NOTES, text)

    def test_titles_cannot_create_links_tags_or_table_cells(self):
        self.export(DAY)
        text = self.note(DAY)
        self.assertIn(r"Project \#1 \[draft\] \| v2", text)
        self.assertNotIn("Project #1", text)
        self.assertEqual(md("[[x]] #tag <b>"), r"\[\[x\]\] \#tag \<b\>")

    def test_final_notes_are_not_rewritten_but_my_notes_survive_refresh(self):
        self.with_commit()
        self.export(TODAY, in_progress=True, summarizer=None)
        path = self.vault / "Daily" / f"{TODAY.isoformat()}.md"
        path.write_text(path.read_text() + "Met Priya about the launch.\n")
        self.assertEqual(self.export(TODAY, in_progress=True, summarizer=None), IN_PROGRESS)
        self.assertIn("Met Priya about the launch.", self.note(TODAY))
        self.export(DAY)
        self.assertIsNone(self.export(DAY))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.export(DAY, force=True), FINAL)

    def test_without_the_model_the_note_is_still_useful_and_retried(self):
        self.with_commit()
        def broken(prompt, system):
            raise ConnectionRefusedError("Ollama is not running")
        self.assertEqual(self.export(DAY, summarizer=broken), NEEDS_SUMMARY)
        self.assertIn("- **shop-api**: Add an export for refunds\n", self.note(DAY))
        self.assertIn("*Written by DayPaw on this Mac.", self.note(DAY))
        self.assertEqual(self.export(DAY), FINAL)
        self.assertIn("Added an export for refunds", self.note(DAY))

    def test_a_day_stops_waiting_for_the_model(self):
        self.with_commit()
        def broken(prompt, system):
            raise ConnectionRefusedError("Ollama is not running")
        for today, status in ((date(2026, 3, 5), NEEDS_SUMMARY), (date(2026, 3, 6), FINAL)):
            res = export_days(self.store, self.cfg, today, tz=UTC, summarizer=broken, home=self.home)
            self.assertEqual(res[DAY], status)
        self.assertIn("- **shop-api**: Add an export for refunds\n", self.note(DAY))

    def test_a_day_without_commits_needs_no_model(self):
        self.assertEqual(self.export(DAY), FINAL)
        self.assertEqual(self.calls, [])
        self.assertIn("(Editor, 30m)", self.note(DAY))

    def test_never_overwrites_a_file_daypaw_did_not_write(self):
        path = self.vault / "Daily" / f"{DAY.isoformat()}.md"
        path.parent.mkdir(parents=True)
        path.write_text("# My own journal\n")
        self.assertIsNone(self.export(DAY))
        self.assertEqual(path.read_text(), "# My own journal\n")

    def test_export_days_finishes_past_days_and_refreshes_today(self):
        self.with_commit()
        res = export_days(self.store, self.cfg, TODAY, tz=UTC, summarizer=self.summarizer,
                          home=self.home)
        self.assertEqual(res[DAY], FINAL)
        self.assertEqual(res[TODAY], IN_PROGRESS)
        self.assertEqual(len(self.calls), 1)  # today is never sent to the model
        self.assertIn("The day isn't over yet", self.note(TODAY))
        self.assertFalse((self.vault / "Daily" / "2026-03-01.md").exists())  # no data, no note

    def test_exclusions_apply_to_notes(self):
        cfg = parse_config({"excluded_title_keywords": ["project"],
                            "obsidian": {"vault": str(self.vault)}})
        export_day(self.store, cfg, DAY, tz=UTC, summarizer=None, in_progress=False, home=self.home)
        text = self.note(DAY)
        self.assertNotIn("notes.md", text)
        self.assertIn("Browser", text)

    def test_synced_vaults_are_refused(self):
        icloud = self.home / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents"
        self.assertIn("cloud-synced", sync_problem(icloud, self.home))
        self.assertIn("cloud-synced", sync_problem(self.home / "Dropbox" / "Vault", self.home))
        self.assertIsNone(sync_problem(self.vault, self.home))
        (self.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Documents").mkdir(parents=True)
        self.assertIn("iCloud Desktop", sync_problem(self.home / "Documents" / "V", self.home))
        obs = self.vault / ".obsidian"
        obs.mkdir(parents=True)
        (obs / "community-plugins.json").write_text(json.dumps(["obsidian-git"]))
        self.assertIn("obsidian-git", sync_problem(self.vault, self.home))
        with self.assertRaises(VaultError):
            self.export(DAY)
        self.assertFalse((self.vault / "Daily").exists())
        (obs / "community-plugins.json").write_text("[]")
        (obs / "core-plugins.json").write_text(json.dumps({"sync": True}))
        self.assertIn("Obsidian Sync", sync_problem(self.vault, self.home))

    def test_synced_vault_allowed_only_when_config_says_so(self):
        icloud = self.home / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents"
        for allow in ({}, {"allow_synced_vault": "yes"}):
            cfg = parse_config({"obsidian": {"vault": str(icloud), **allow}})
            with self.assertRaises(VaultError):
                export_day(self.store, cfg, DAY, tz=UTC, summarizer=None, in_progress=False, home=self.home)
        cfg = parse_config({"obsidian": {"vault": str(icloud), "folder": "DayPaw",
                                         "allow_synced_vault": True}})
        export_day(self.store, cfg, DAY, tz=UTC, summarizer=None, in_progress=False, home=self.home)
        self.assertTrue((icloud / "DayPaw" / f"{DAY.isoformat()}.md").exists())

    def test_summary_asked_for_today_survives_refreshes(self):
        self.export(TODAY, in_progress=True, summarizer=None,
                    written=("m1", "## Overview\nYou fixed the export bug."))
        text = self.note(TODAY)
        self.assertIn("#### Overview", text)  # can't break the note's own sections
        self.assertIn("before the day ended", text)
        self.assertEqual(self.export(TODAY, in_progress=True, summarizer=None), IN_PROGRESS)
        text = self.note(TODAY)
        self.assertIn("You fixed the export bug.", text)
        self.assertNotIn("The day isn't over yet", text)
        self.assertEqual(text.count("Written by m1"), 1)

    def test_summarize_command_saves_into_the_note(self):
        from daypaw import cli
        from daypaw.paths import Paths
        paths = Paths(Path(self.tmp.name) / "data")
        paths.root.mkdir(parents=True, exist_ok=True)
        cli._save_summary(self.cfg, self.store, paths, DAY, "gpt-oss:20b", "You shipped v2.")
        text = self.note(DAY)
        self.assertIn("You shipped v2.", text)
        self.assertIn("daypaw_status: final", text)
        self.assertIn('summary_model: "gpt-oss:20b"', text)

    def test_export_plist(self):
        p = plistlib.loads(build_export_plist("/usr/bin/python3", Path("/data")))
        self.assertEqual(p["Label"], EXPORT_LABEL)
        self.assertEqual(p["ProgramArguments"][-1], "export")
        self.assertEqual(p["StartInterval"], 1800)
        self.assertTrue(p["RunAtLoad"])


if __name__ == "__main__":
    unittest.main()
