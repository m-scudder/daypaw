import json
import tempfile
import time
import unittest
from pathlib import Path

from daypaw.config import DEFAULT_CONFIG, Config, ConfigError, ConfigWatcher, load_config, normalize_app, parse_config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "config.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_missing_file_is_created_with_defaults(self):
        cfg = load_config(self.path)
        self.assertTrue(self.path.exists())
        self.assertEqual(json.loads(self.path.read_text()), DEFAULT_CONFIG)
        self.assertFalse(cfg.is_excluded("Anything", "at all"))

    def test_app_exclusion_is_case_insensitive_and_ignores_extension(self):
        cfg = parse_config({"excluded_apps": ["1Password", "KeePass.exe"]})
        self.assertTrue(cfg.is_excluded("1password", "Vault"))
        self.assertTrue(cfg.is_excluded("keepass", ""))
        self.assertTrue(cfg.is_excluded("KeePass.EXE", ""))
        self.assertFalse(cfg.is_excluded("Editor", "notes"))

    def test_title_keyword_substring_match(self):
        cfg = parse_config({"excluded_title_keywords": ["Bank", "incognito"]})
        self.assertTrue(cfg.is_excluded("Browser", "My bank statement"))
        self.assertTrue(cfg.is_excluded("Browser", "New Incognito Tab"))
        self.assertFalse(cfg.is_excluded("Browser", "News"))

    def test_blank_entries_are_ignored(self):
        cfg = parse_config({"excluded_title_keywords": ["", "  "]})
        self.assertFalse(cfg.is_excluded("A", "anything"))

    def test_invalid_json_raises_clear_error(self):
        self.path.write_text("{ not json")
        with self.assertRaises(ConfigError) as cm:
            load_config(self.path)
        self.assertIn("not valid JSON", str(cm.exception))

    def test_wrong_types_raise(self):
        with self.assertRaises(ConfigError):
            parse_config({"excluded_apps": "Slack"})

    def test_watcher_reloads_on_change_and_reports_errors(self):
        self.path.write_text(json.dumps({"excluded_apps": []}))
        w = ConfigWatcher(self.path)
        self.assertFalse(w.get().is_excluded("Slack", ""))
        time.sleep(0.01)
        self.path.write_text(json.dumps({"excluded_apps": ["Slack"], "x": 1}))
        self.assertTrue(w.get().is_excluded("Slack", ""))
        self.path.write_text("{broken")
        with self.assertRaises(ConfigError):
            w.get()

    def test_normalize(self):
        self.assertEqual(normalize_app(" Google Chrome.app "), "google chrome")
        self.assertEqual(normalize_app("chrome.exe"), "chrome")

    def test_summary_defaults_merge(self):
        cfg = parse_config({"summary": {"model": "qwen2.5:32b"}})
        self.assertEqual(cfg.summary["model"], "qwen2.5:32b")
        self.assertEqual(cfg.summary["ollama_host"], "127.0.0.1")
        self.assertIsInstance(Config().summary, dict)


if __name__ == "__main__":
    unittest.main()
