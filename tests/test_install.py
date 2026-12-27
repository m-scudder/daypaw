"""Install, setup and update, in a made-up home folder. launchctl is never called."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from daypaw import cli, service
from daypaw.accivelle import load_state, save_state
from daypaw.adapters.base import NO_ACCESSIBILITY
from daypaw.llm import EmptyAnswer, LLMError
from daypaw.obsidian import write_summary
from daypaw.paths import Paths

ROOT = Path(__file__).resolve().parent.parent


class HomeCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve()
        self.paths = Paths(self.home / "data")
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": "/usr/bin", "SHELL": "/bin/zsh"}),
                  mock.patch.object(cli.netguard, "install")):
            p.start()
            self.addCleanup(p.stop)

    def run_cmd(self, fn, **args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = fn(SimpleNamespace(**args), self.paths)
        return code, out.getvalue()


@unittest.skipIf(os.name == "nt", "macOS only")
class LauncherTests(HomeCase):
    def test_command_works_in_a_new_terminal_and_goes_away_cleanly(self):
        profile = self.home / ".zprofile"
        profile.write_text("export A=1")  # no newline at the end
        self.assertTrue(service.install_launcher("/usr/bin/python3").exists())
        self.assertEqual(service.add_to_path(), profile)
        self.assertIsNone(service.add_to_path())  # once is enough
        self.assertEqual(profile.read_text(), f"export A=1\n{service.PATH_LINE}\n")
        service.remove_from_path()
        self.assertEqual(profile.read_text(), "export A=1\n")

    def test_someone_elses_command_is_left_alone(self):
        target = self.home / ".local/bin/daypaw"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\necho mine\n")
        self.assertIsNone(service.install_launcher("/usr/bin/python3"))
        self.assertIn("mine", target.read_text())

    def test_uninstall_removes_only_an_installed_copy(self):
        app = self.home / ".daypaw/app"
        app.mkdir(parents=True)
        with mock.patch.object(service, "_unload_agent", return_value=[]):
            service.uninstall_mac()  # running from a checkout
            self.assertTrue(app.exists())
            with mock.patch.object(service, "PROJECT_ROOT", app):
                (app / ".git").mkdir()
                service.uninstall_mac()
                self.assertTrue(app.exists())
                (app / ".git").rmdir()
                service.uninstall_mac()
        self.assertFalse(app.parent.exists())
        self.assertTrue(self.paths.root.exists())


class SetupTests(HomeCase):
    blocked = ()  # what each run of the background job finds

    def export(self):
        if self.blocked:
            now, *self.blocked = self.blocked
            cli._save_notes_state(self.paths, now)

    def test_a_blocked_notes_folder_is_explained(self):
        self.blocked = [True, True, False]
        code, out, run = self.setup_with(last_result="recorded", problems=[])
        self.assertEqual((code, run.call_count), (0, 2))
        self.assertIn("Full Disk Access", out)
        self.assertIn("DayPaw is recording", out)

    def test_a_python_inside_xcode_needs_permission_for_xcode(self):
        from daypaw.adapters import base
        inside = "Contents/Developer/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app"
        for python, wanted in ((f"/Applications/Xcode.app/{inside}", "/Applications/Xcode.app"),
                               ("/Library/Python3.framework/Resources/Python.app", "/Library/Python3.framework/Resources/Python.app"),
                               ("/usr/local/bin/python3.12", "/usr/local/bin/python3.12")):
            with mock.patch.object(base, "permission_target", return_value=python):
                self.assertEqual(base.files_permission_target(), wanted)

    def test_status_says_when_notes_are_blocked(self):
        cli._save_notes_state(self.paths, True)
        self.assertIn("BLOCKED", self.run_cmd(cli.cmd_status)[1])
        cli._save_notes_state(self.paths, False)
        self.assertNotIn("BLOCKED", self.run_cmd(cli.cmd_status)[1])

    def setup_with(self, wait=3, **status):
        self.paths.status.write_text(json.dumps({"last_tick_utc": int(time.time()) + 5, **status}))
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(subprocess, "run") as run, \
                mock.patch.object(cli.time, "sleep"), mock.patch.object(service, "export_now", side_effect=self.export):
            code, out = self.run_cmd(cli.cmd_setup, wait=wait)
        return code, out, run

    def test_ready(self):
        self.blocked = [False]
        code, out, run = self.setup_with(last_result="recorded", problems=[])
        self.assertEqual(code, 0)
        self.assertIn("DayPaw is recording", out)
        run.assert_not_called()

    def test_missing_permission_opens_settings_once(self):
        code, out, run = self.setup_with(wait=0.05, last_result="recorded", problems=[NO_ACCESSIBILITY])
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 2)
        self.assertIn("Drag the Python app", out)

    def test_an_old_reading_proves_nothing(self):
        code, out, _ = self.setup_with(wait=0.05, last_tick_utc=1, last_result="recorded", problems=[])
        self.assertEqual(code, 1)

    def test_paused(self):
        self.assertIn("paused", self.setup_with(last_result="paused")[1])


class AccivelleStaysQuietTests(HomeCase):
    def test_never_mentioned_until_connected(self):
        out = self.run_cmd(cli.cmd_status)[1] + cli.build_parser().format_help()
        self.assertNotIn("ccivelle", out)
        self.assertEqual(cli.build_parser().parse_args(["connect"]).func, cli.cmd_connect)

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_uninstall_and_reinstall_end_the_connection(self):
        for fn, step in ((cli.cmd_uninstall, "uninstall_mac"), (cli.cmd_install, "install_mac")):
            save_state(self.paths.accivelle, {"days": {"2026-03-02": {"hash": "x"}}, "connected": True})
            with mock.patch.object(service, step, return_value=[]):
                self.run_cmd(fn)
            state = load_state(self.paths.accivelle)
            self.assertFalse(state["connected"])
            self.assertIn("2026-03-02", state["days"])  # nothing is sent twice after connecting again

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_update_keeps_a_working_connection(self):
        save_state(self.paths.accivelle, {"days": {}, "connected": True})
        plist = service.mac_plist_path(service.SYNC_LABEL)
        plist.parent.mkdir(parents=True)
        plist.write_text("")
        with mock.patch.object(service, "install_mac", return_value=[]):
            self.run_cmd(cli.cmd_install)
        self.assertTrue(load_state(self.paths.accivelle)["connected"])


class VaultTests(HomeCase):
    def vault(self, folder=None, allow_sync=False):
        return self.run_cmd(cli.cmd_vault, folder=folder, allow_sync=allow_sync)[1]

    def test_change_keeps_other_settings(self):
        self.vault()
        data = json.loads(self.paths.config.read_text())
        data["excluded_apps"] = ["Notes"]
        self.paths.config.write_text(json.dumps(data))
        self.assertIn("My Vault", self.vault("~/My Vault"))
        after = json.loads(self.paths.config.read_text())
        self.assertEqual((after["excluded_apps"], after["obsidian"]["vault"]), (["Notes"], str(self.home / "My Vault")))

    def test_a_synced_folder_needs_consent(self):
        synced = str(self.home / "Dropbox" / "Vault")
        with mock.patch("daypaw.obsidian.sync_problem", return_value="it is in Dropbox"):
            with self.assertRaises(SystemExit):
                self.vault(synced)
            self.vault(synced, allow_sync=True)
        self.assertTrue(json.loads(self.paths.config.read_text())["obsidian"]["allow_synced_vault"])


class UpdateTests(HomeCase):
    def test_a_checkout_is_not_replaced(self):
        with mock.patch.object(os, "execv") as go:
            code, out = self.run_cmd(cli.cmd_update)
        self.assertEqual(code, 1)
        self.assertIn("git pull", out)
        go.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_installer_refuses_to_replace_a_checkout(self):
        repo, agents = self.home / "code", self.home / "Library/LaunchAgents"
        (repo / ".git").mkdir(parents=True)
        agents.mkdir(parents=True)
        with mock.patch.object(service, "PROJECT_ROOT", repo):
            (agents / "test.daypaw.recorder.plist").write_bytes(service.build_plist("/usr/bin/python3", self.home))
        res = subprocess.run(["/bin/bash", str(ROOT / "install.sh")], capture_output=True, text=True, timeout=30,
                             env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", "DAYPAW_LABEL": "test.daypaw",
                                  "DAYPAW_TARBALL": "file:///nowhere"})
        self.assertEqual(res.returncode, 1)
        self.assertIn("already runs DayPaw from", res.stderr)


class RetryTests(unittest.TestCase):
    class Plan:
        def prompt(self):
            return "1. add x"

        def check(self, reply):
            return {1: reply} if reply.startswith("Added") else {}

        def render(self, words=None):
            return (words or {}).get(1, "add x")

    def ask(self, *replies):
        self.calls = mock.Mock(side_effect=[r if isinstance(r, Exception) else ("m", r) for r in replies])
        return write_summary(self.Plan(), self.calls)

    def test_unusable_answers_get_one_more_try(self):
        self.assertEqual(self.ask(EmptyAnswer("empty"), "Added x")[:2], ("m", "Added x"))
        self.assertEqual(self.ask("Hmm", "Added x")[:2], ("m", "Added x"))
        model, text, error = self.ask("Hmm", EmptyAnswer("empty"))
        self.assertEqual((text, self.calls.call_count), ("add x", 2))
        self.assertIsInstance(error, EmptyAnswer)

    def test_no_second_try_when_ollama_is_missing(self):
        self.assertIsInstance(self.ask(LLMError("not running"))[2], LLMError)
        self.assertEqual(self.calls.call_count, 1)


if __name__ == "__main__":
    unittest.main()
