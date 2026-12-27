"""The menu bar cat, timed pause and a Homebrew install, with made-up data. launchctl is never called."""

import json
import os
import plistlib
import subprocess
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from daypaw import cli, service
from daypaw.config import ConfigWatcher
from daypaw.recorder import Recorder
from daypaw.store import Store

from test_install import ROOT, HomeCase

KEG = Path("/opt/homebrew/opt/daypaw/libexec")


class PauseTests(HomeCase):
    def recorder(self, **more):
        store = Store(self.paths.db)
        self.addCleanup(store.close)
        return Recorder(SimpleNamespace(lock_apps=()), store, ConfigWatcher(self.paths.config), self.paths.pause,
                        log=lambda m: None, **more)

    def test_a_timed_pause_ends_by_itself(self):
        r = self.recorder()
        self.run_cmd(cli.cmd_pause, minutes=60)
        now = int(time.time())
        self.assertTrue(r._paused(now + 3500))
        self.assertFalse(r._paused(now + 3601))
        self.assertFalse(self.paths.pause.exists())

    def test_an_open_pause_or_an_unreadable_one_stays(self):
        r = self.recorder()
        self.run_cmd(cli.cmd_pause, minutes=60)
        self.run_cmd(cli.cmd_pause, minutes=None)  # replaces the timed one
        self.assertTrue(r._paused(int(time.time()) + 10**6))
        self.paths.pause.write_text("soon")
        self.assertTrue(r._paused(int(time.time())))

    def test_pause_length_is_checked(self):
        for bad in (0, -5, 10**6, float("nan")):
            with self.assertRaises(SystemExit):
                self.run_cmd(cli.cmd_pause, minutes=bad)
        self.assertFalse(self.paths.pause.exists())

    def test_active_time_counts_only_active_sessions_of_the_day(self):
        store = Store(self.paths.db)
        self.addCleanup(store.close)
        store.open_session(1000, 1600, "A", "", "active")
        store.open_session(1600, 9000, "A", "", "idle")
        store.open_session(90000, 90060, "A", "", "active")
        self.assertEqual(store.active_seconds(0, 86400), 600)

    def test_recorder_makes_way_for_an_upgrade_and_stops_when_removed(self):
        old, new, link = self.home / "1", self.home / "2", self.home / "opt"
        old.mkdir(), new.mkdir()
        link.symlink_to(old)
        r = self.recorder(code=link)
        self.assertEqual(r.outdated(0), "")
        link.unlink()
        self.assertEqual(r.outdated(10), "")  # halfway through an upgrade
        link.symlink_to(new)
        self.assertIn("updated", r.outdated(20))
        link.unlink()
        self.assertEqual(r.outdated(30), "")
        self.assertIn("removed", r.outdated(95))
        self.assertEqual(self.recorder().outdated(0), "")  # not a Homebrew copy


class BrewTests(HomeCase):
    def test_jobs_use_the_path_that_survives_upgrades(self):
        self.assertEqual(service._brew_root(Path("/opt/homebrew/Cellar/daypaw/1.2.0/libexec")), KEG)
        for other in ("/Users/me/.daypaw/app", "/Users/me/daypaw", "/libexec"):
            self.assertIsNone(service._brew_root(Path(other)))

    def test_a_removed_program_is_not_restarted_for_ever(self):
        with mock.patch.object(service, "BREW_ROOT", KEG):
            self.assertEqual(plistlib.loads(service.build_plist("p", self.home))["KeepAlive"], {"PathState": {str(KEG): True}})
        self.assertIs(plistlib.loads(service.build_plist("p", self.home))["KeepAlive"], True)

    def test_moving_to_homebrew_removes_the_older_copy_but_never_a_checkout(self):
        app = self.home / ".daypaw/app"
        for checkout in (False, True):
            app.mkdir(parents=True)
            if checkout:
                (app / ".git").mkdir()
            service.install_launcher("/usr/bin/python3")
            with mock.patch.object(service, "BREW_ROOT", KEG), mock.patch.object(service, "_load_agent"), \
                    mock.patch.object(service, "start_menu"):
                service.install_mac(self.paths.root)
            self.assertEqual(app.exists(), checkout)
            self.assertFalse((self.home / ".local/bin/daypaw").exists())

    def test_setup_installs_a_new_version_first(self):
        for copy, wanted in (({}, 1), ({"root": str(KEG), "version": "0.1"}, 1), ({"root": str(KEG), "version": cli.__version__}, 0)):
            with mock.patch.object(service, "BREW_ROOT", KEG), mock.patch.object(service, "PROJECT_ROOT", KEG), \
                    mock.patch.object(service, "mac_is_loaded", return_value=True), \
                    mock.patch.object(service, "installed_copy", return_value=copy), \
                    mock.patch.object(cli.sys, "platform", "darwin"), mock.patch.object(cli, "cmd_install") as install:
                self.run_cmd(cli.cmd_setup, wait=0)
            self.assertEqual(install.call_count, wanted, copy)


class MenuTests(HomeCase):
    def test_a_hidden_menu_stays_hidden_after_an_update(self):
        for hidden in (True, False):
            if hidden:
                self.paths.menu_off.touch()
            else:
                self.paths.menu_off.unlink()
            with mock.patch.object(service, "_load_agent"), mock.patch.object(service, "start_menu") as start:
                service.install_mac(self.paths.root)
            self.assertEqual(start.called, not hidden)

    def test_a_cat_that_cannot_be_built_does_not_stop_the_recorder(self):
        with mock.patch.object(service, "_load_agent"), mock.patch.object(service, "start_menu", side_effect=RuntimeError("no swift")):
            self.assertIn("No cat for now: no swift", service.install_mac(self.paths.root))

    def test_a_problem_is_shown_as_a_page(self):
        self.paths.wanted.write_text("week")
        with mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.run_cmd(cli.cmd_show)
        self.assertFalse(self.paths.wanted.exists())  # tells the cat it is done
        shown = Path(run.call_args[0][0][1])
        self.assertEqual(shown.name, "message.html")
        for words in ("<h1>Nothing to show yet</h1>", "There is no note"):
            self.assertIn(words, shown.read_text(encoding="utf-8"))

    def test_opening_today_asks_git_once(self):
        store = Store(self.paths.db)
        start = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        store.open_session(start, start + 600, "Editor", "", "active")
        store.close()
        self.paths.config.write_text(json.dumps({"obsidian": {"vault": str(self.home / "Vault")}}))
        with mock.patch("daypaw.gitwork.for_report", return_value=[]) as git:
            code, _ = self.run_cmd(cli.cmd_open, date=None, week=False, no_open=True)
        self.assertEqual((code, git.call_count), (0, 1))

    def test_menu_source_has_no_network_or_database_code(self):
        source = (ROOT / "daypaw/menu.swift").read_text(encoding="utf-8")
        for word in ("URLSession", "import Network", "http", "sqlite", "daypaw.db", "socket"):
            self.assertNotIn(word, source)


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class MenuProgramTests(HomeCase):
    @classmethod
    def setUpClass(cls):
        import tempfile

        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        cls.menu = Path(d.name) / "menu"
        res = subprocess.run(["/usr/bin/xcrun", "swiftc", "-Onone", "-o", str(cls.menu), str(ROOT / "daypaw/menu.swift")],
                             capture_output=True, text=True)
        if res.returncode:
            raise unittest.SkipTest("no Swift compiler")

    def ask(self, *args):
        res = subprocess.run([str(self.menu), "--python", sys.executable, "--root", str(ROOT), "--data", str(self.paths.root),
                              "--labels", "test.nothing", *args], capture_output=True, text=True, timeout=30)
        return res.stdout.splitlines()

    def status(self, **changes):
        self.paths.status.write_text(json.dumps({"last_tick_utc": time.time(), "last_result": "recorded", "state": "active",
                                                 "problems": [], "active_day": datetime.now().date().isoformat(),
                                                 "active_today": 3 * 3600 + 5 * 60, **changes}))

    def test_what_the_menu_says(self):
        self.assertEqual(self.ask("--print")[0], "Not recording  (info)")
        self.status()
        lines = self.ask("--print")
        self.assertEqual(lines[:2], ["Recording  (info)", "3h 05m active today  (info)"])
        self.assertNotIn("Fix This…", lines)
        self.status(active_day="2001-01-01")
        self.assertNotIn("active today", "".join(self.ask("--print")))
        self.status(problems=["x"])
        self.assertIn("Fix This…", self.ask("--print"))
        self.status()
        self.paths.notes.write_text(json.dumps({"blocked": True}))
        self.assertEqual(self.ask("--print")[0], "Notes can't be saved  (info)")

    def test_pressing_pause_and_resume(self):
        self.status()
        self.ask("--press", "Pause for 1 Hour")
        self.assertAlmostEqual(float(self.paths.pause.read_text()), time.time() + 3600, delta=30)
        self.assertTrue(self.ask("--print")[0].startswith("Paused until "))
        self.ask("--press", "Resume Recording")
        self.assertFalse(self.paths.pause.exists())
        self.ask("--press", "Pause Until I Resume")
        self.assertEqual(self.ask("--print")[0], "Paused  (info)")

    def test_pressing_open_leaves_a_note_for_the_job(self):
        for title, what in (("Open Today", "today"), ("Open Latest Weekly Recap", "week"), ("Open Notes Folder", "folder")):
            self.ask("--press", title)  # its launchd job doesn't exist here
            self.assertEqual(self.paths.wanted.read_text(), what)
