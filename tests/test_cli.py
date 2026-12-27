"""CLI commands in child processes (each installs the network guard) against a temp folder."""

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from daypaw.service import build_plist, launcher_script
from daypaw.store import Store
from tests.fakes import ts

ROOT = Path(__file__).resolve().parent.parent


class CLITests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.data = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def cli(self, *args):
        env = dict(os.environ, DAYPAW_DATA_DIR=str(self.data), PYTHONPATH=str(ROOT))
        return subprocess.run([sys.executable, "-m", "daypaw", *args], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)

    def seed(self):
        store = Store(self.data / "daypaw.db")
        start = ts(2026, 3, 2, 12)
        store.open_session(start, start + 1800, "Editor", "plan.md", "active")
        store.open_session(start + 1800, start + 2400, "Browser", "Secret project", "active")
        store.close()
        (self.data / "config.json").write_text(json.dumps({"excluded_title_keywords": ["secret"]}))

    def test_today_on_empty_database(self):
        res = self.cli("today")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("No active time", res.stdout)
        self.assertTrue((self.data / "config.json").exists())

    def test_today_and_digest_apply_exclusions(self):
        self.seed()
        for cmd in (["today", "--date", "2026-03-02"], ["digest", "--date", "2026-03-02"],
                    ["summarize", "--dry-run", "--date", "2026-03-02"]):
            with self.subTest(cmd=cmd):
                res = self.cli(*cmd)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("Editor", res.stdout)
                self.assertNotIn("Secret", res.stdout)

    def test_pause_and_resume(self):
        self.assertEqual(self.cli("pause").returncode, 0)
        self.assertTrue((self.data / "pause").exists())
        self.assertEqual(self.cli("resume").returncode, 0)
        self.assertFalse((self.data / "pause").exists())

    def test_bad_date(self):
        res = self.cli("today", "--date", "March")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("YYYY-MM-DD", res.stderr)

    def test_invalid_config_is_reported(self):
        (self.data / "config.json").write_text("{nope")
        res = self.cli("today")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not valid JSON", res.stderr)

    def test_plist_and_launcher_content(self):
        plist = plistlib.loads(build_plist("/usr/bin/python3", self.data))
        self.assertEqual(plist["ProgramArguments"][-1], "run")
        self.assertTrue(plist["KeepAlive"])
        self.assertIn(str(ROOT), plist["EnvironmentVariables"]["PYTHONPATH"])

    @unittest.skipIf(os.name == "nt", "shell script")
    def test_launcher_ignores_code_in_the_current_folder(self):
        script = self.data / "launch"
        script.write_text(launcher_script(sys.executable))
        for name in ("daypaw", "json"):
            (self.data / name).mkdir()
            (self.data / name / "__init__.py").write_text("raise SystemExit('wrong code')")
        res = subprocess.run(["/bin/sh", str(script), "--version"], cwd=self.data, capture_output=True, text=True)
        self.assertIn("DayPaw", res.stdout, res.stderr)


class CatTests(unittest.TestCase):
    def test_job_gets_only_the_status_file(self):
        import plistlib
        from pathlib import Path
        from daypaw import service

        p = plistlib.loads(service.build_cat_plist(Path("/d/daypaw-cat"), Path("/d/status.json"), Path("/d/accivelle.json"), 120, 5400))
        self.assertEqual(p["ProgramArguments"], ["/d/daypaw-cat", "--status", "/d/status.json", "--sync", "/d/accivelle.json",
                                                 "--every", "120", "--stretch", "5400", "--labels", service._LABELS])

    def test_corner_is_kept_after_an_update(self):
        import plistlib
        import tempfile
        from pathlib import Path
        from unittest import mock
        from daypaw import service

        with tempfile.TemporaryDirectory() as tmp:
            plist = Path(tmp) / "cat.plist"
            for corner in (True, False):
                data = service.build_cat_plist(Path("/d/cat"), Path("/d/s"), Path("/d/a"), 60, 0, corner)
                self.assertEqual("--corner" in plistlib.loads(data)["ProgramArguments"], corner)
                plist.write_bytes(data)
                with mock.patch.object(service, "mac_plist_path", return_value=plist), \
                        mock.patch.object(service, "start_cat") as start:
                    service._refresh_cat("paths")
                start.assert_called_once_with("paths", 60, 0, corner=corner)

    def test_open_job_stays_while_either_cat_is_here(self):
        from unittest import mock
        from daypaw import service

        for stop, other in ((service.stop_menu, service.CAT_LABEL), (service.stop_cat, service.MENU_LABEL)):
            for here in (True, False):
                asked = []

                def plist_path(label=service.LABEL):
                    asked.append(label)
                    return mock.Mock(exists=lambda: here)

                with mock.patch.object(service, "mac_plist_path", plist_path), \
                        mock.patch.object(service, "_unload_agent", side_effect=lambda label: [label]):
                    self.assertEqual(service.OPEN_LABEL in stop(), not here)
                self.assertEqual(asked, [other])

    def test_cat_source_has_no_network_or_database_code(self):
        from pathlib import Path
        import daypaw

        source = Path(daypaw.__file__).with_name("cat.swift").read_text(encoding="utf-8")
        for word in ("URLSession", "import Network", "http", "socket", "daypaw.db", "sqlite"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
