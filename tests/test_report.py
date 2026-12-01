import unittest
from datetime import date

from daypaw.config import Config, parse_config
from daypaw.report import build_day_report, build_summary_prompt, format_digest, format_today, title_coverage
from daypaw.store import Store
from daypaw.timeutil import format_duration
from tests.fakes import KOLKATA, UTC, ts

DAY = date(2026, 3, 2)


def seeded_store(tz=UTC):
    s = Store(":memory:")
    base = ts(2026, 3, 2, 9, 0, 0, tz=tz)
    s.open_session(base, base + 3600, "Editor", "report.md", "active")
    s.open_session(base + 3600, base + 4500, "Browser", "Docs — search", "active")
    s.open_session(base + 4500, base + 5100, "", "", "idle")
    s.open_session(base + 5100, base + 5400, "Editor", "report.md", "active")
    s.open_session(base + 5400, base + 5700, "Browser", "Bank — statement", "active")
    # Previous day's session overlapping midnight must be clipped.
    prev = ts(2026, 3, 1, 23, 50, 0, tz=tz)
    s.open_session(prev, prev + 1200, "Terminal", "build", "active")
    return s


class ReportTests(unittest.TestCase):
    def test_totals_by_app_and_title(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        self.assertEqual(dict(r.by_app), {"Editor": 3900, "Browser": 1200, "Terminal": 600})
        self.assertEqual(r.idle_seconds, 600)
        self.assertEqual(r.active_seconds, 5700)
        self.assertEqual(r.by_title[0], ("Editor", "report.md", 3900))

    def test_exclusions_reapplied_at_report_time(self):
        cfg = parse_config({"excluded_title_keywords": ["bank"]})
        r = build_day_report(seeded_store(), cfg, DAY, UTC)
        text = format_today(r, UTC) + format_digest(r, UTC)
        self.assertNotIn("Bank", text)
        self.assertEqual(dict(r.by_app)["Browser"], 900)

    def test_today_output_in_local_time(self):
        store = seeded_store(KOLKATA)
        r = build_day_report(store, Config(), DAY, KOLKATA)
        out = format_today(r, KOLKATA)
        self.assertIn("First 00:00", out)  # clipped previous-day session starts at local midnight
        self.assertIn("Active time by app", out)
        self.assertIn("Editor", out)

    def test_empty_day(self):
        r = build_day_report(Store(":memory:"), Config(), DAY, UTC)
        self.assertIn("No active time", format_today(r, UTC))

    def test_hourly_sums_to_active(self):
        r = build_day_report(seeded_store(KOLKATA), Config(), DAY, KOLKATA)
        self.assertEqual(sum(r.hourly.values()), r.active_seconds)

    def test_focus_blocks_and_switches(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        app, a, b = r.focus_blocks[0]
        self.assertEqual((app, b - a), ("Editor", 3600))
        self.assertGreaterEqual(r.switches, 3)

    def test_prompt_without_titles_has_no_titles(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        prompt = build_summary_prompt(r, UTC, include_titles=False)
        self.assertNotIn("report.md", prompt)
        self.assertIn("Editor", prompt)
        self.assertIn("report.md", build_summary_prompt(r, UTC, include_titles=True))

    def test_title_coverage(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        self.assertEqual(r.titled_seconds, r.active_seconds)
        self.assertEqual(title_coverage(r), 100)
        s = Store(":memory:")
        base = ts(2026, 3, 2, 9, 0, 0)
        s.open_session(base, base + 300, "Editor", "notes.md", "active")
        s.open_session(base + 300, base + 1200, "Editor", "", "active")
        r = build_day_report(s, Config(), DAY, UTC)
        self.assertEqual(title_coverage(r), 25)
        self.assertEqual(title_coverage(build_day_report(Store(":memory:"), Config(), DAY, UTC)), 0)

    def test_timeline_in_order_with_main_title(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        base = ts(2026, 3, 2, 9, 0, 0)
        self.assertEqual([x[2] for x in r.timeline], ["Terminal", "Editor", "Browser", "Editor", "Browser"])
        self.assertEqual(r.timeline[1], (base, base + 3600, "Editor", "report.md"))
        digest = format_digest(r, UTC)
        self.assertIn("09:00–10:00 Editor — report.md", digest)
        self.assertNotIn("report.md", format_digest(r, UTC, include_titles=False))

    def test_timeline_skips_short_stretches(self):
        s = Store(":memory:")
        base = ts(2026, 3, 2, 9, 0, 0)
        s.open_session(base, base + 60, "Chat", "hi", "active")
        s.open_session(base + 60, base + 600, "Editor", "main.py", "active")
        r = build_day_report(s, Config(), DAY, UTC)
        self.assertEqual([x[2] for x in r.timeline], ["Editor"])

    def test_prompt_asks_for_tasks_only_when_titles_exist(self):
        r = build_day_report(seeded_store(), Config(), DAY, UTC)
        self.assertIn("**Done**", build_summary_prompt(r, UTC))
        self.assertNotIn("Window titles are missing", build_summary_prompt(r, UTC))
        s = Store(":memory:")
        base = ts(2026, 3, 2, 9, 0, 0)
        s.open_session(base, base + 900, "Editor", "", "active")
        prompt = build_summary_prompt(build_day_report(s, Config(), DAY, UTC), UTC)
        self.assertIn("Window titles are missing", prompt)

    def test_tidy_summary_spacing(self):
        from daypaw.report import tidy_summary
        raw = "**Done**  \n\n• **api** – Added refunds\n\n- Fixed webhooks\n**In progress**\n* ledger work\n**Time:** 3h"
        self.assertEqual(tidy_summary(raw),
                         "**Done**\n- **api** – Added refunds\n- Fixed webhooks\n\n**In progress**\n- ledger work\n\n**Time:** 3h")

    def test_format_duration(self):
        self.assertEqual(format_duration(42), "42s")
        self.assertEqual(format_duration(600), "10m")
        self.assertEqual(format_duration(3900), "1h 05m")


if __name__ == "__main__":
    unittest.main()
