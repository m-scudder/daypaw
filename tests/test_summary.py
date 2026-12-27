"""The written summary: facts from code, wording from a model that is checked (synthetic data)."""

import unittest
from datetime import date

from daypaw.config import Config
from daypaw.gitwork import Commit, RepoDay
from daypaw.report import build_day_report
from daypaw.store import Store
from daypaw.summary import build_plan, faithful, for_terminal
from tests.fakes import UTC, ts

DAY = date(2026, 3, 2)
BASE = ts(2026, 3, 2, 9)
CHROME = "Google Chrome"


def day(*rows):
    """rows: (minutes, app, title, url)"""
    s, t = Store(":memory:"), BASE
    for minutes, app, title, *url in rows:
        s.open_session(t, t + minutes * 60, app, title, "active", *(url or [""]))
        t += minutes * 60
    return build_day_report(s, Config(), DAY, UTC)


def repo(name, *subjects, files=(), project=None):
    commits = [Commit(BASE, f"a{i}", x, "main", [("a.py", 5, 1)]) for i, x in enumerate(subjects)]
    return RepoDay(f"/x/{name}", name, project or f"acme/{name}", commits=commits,
                   uncommitted=[(" M", f, 3, 1) for f in files], uncommitted_total=len(files))


def text(rows, repos=(), **kw):
    return for_terminal(build_plan(day(*rows), list(repos), **kw).render())


class FactsTests(unittest.TestCase):
    def test_an_open_project_is_not_in_progress(self):
        out = text([(30, "Code", "a.ts — ledger")], [repo("ledger")])
        self.assertNotIn("In progress", out)
        self.assertIn("**Also worked on**\n- ledger (30m)", out)

    def test_uncommitted_changes_are_in_progress_without_file_names(self):
        out = text([(30, "Code", "a.ts — shop")], [repo("shop", files=["src/refunds/RefundForm.tsx", "src/refunds/useRefund.ts"])])
        self.assertIn("- **shop** (30m): Uncommitted changes in 2 files, around refund form\n", out)
        self.assertNotIn(".ts", out)
        self.assertIn("in 1 file\n", text([(5, "Code", "shop")], [repo("shop", files=["package-lock.json"])]))

    def test_one_client_is_one_line_with_the_time_added_up(self):
        out = text([(20, "Figma", "Harbor Cafe - Menu"), (25, CHROME, "Harbor Cafe proposal - Google Docs",
                    "https://docs.google.com/document/d/1/edit"), (15, "Zoom", "Harbor Cafe review call"),
                    (10, "Mail", "Re: Harbor Cafe private subject")])
        self.assertEqual(out.count("Harbor Cafe"), 2)  # its line and the Time line
        self.assertIn("- **Harbor Cafe** (1h 10m): proposal, Menu, review call", out)
        self.assertNotIn("private subject", out)

    def test_a_projects_pages_count_towards_it_once(self):
        out = text([(30, "Code", "a.ts — shop"), (10, CHROME, "PR", "https://github.com/acme/shop/pull/4")],
                   [repo("shop", "feat: add refunds", files=["ledger.py"])])
        self.assertEqual(out.count("(40m)"), 2)  # Done and Time; not repeated under In progress
        self.assertNotIn("Also worked on", out)
        self.assertIn("**Time:** 40m active. Most on shop (40m)", out)

    def test_personal_things_are_left_out(self):
        out = text([(60, CHROME, "Films", "https://www.netflix.com/b"), (20, CHROME, "Clip - YouTube", "https://www.youtube.com/watch"),
                    (9, CHROME, "Senior Engineer - Careers", "https://jobs.acme.example/1"), (9, "WhatsApp", "Mum"),
                    (9, "Slack", "Ravi (DM) - Acme - Slack"), (9, CHROME, "x - Google Search", "https://www.google.com/search")])
        self.assertEqual(out, "**Also worked on**\n- Slack (9m)\n\n**Time:** 1h 56m active, with little work recorded")

    def test_a_window_belongs_to_the_project_its_file_is_in(self):
        rows = [(30, "Code", "notes.txt — Untitled (Workspace)", "project:/x/ledger"),
                (20, "Code", "form.py — Untitled (Workspace)"), (10, "Terminal", "refunds — -zsh — 80×24"),
                (9, "Code", "index.ts — Untitled (Workspace)")]
        shop = repo("shop", "feat: add refunds")
        shop.commits[0].files = [("ui/refunds/form.py", 5, 1), ("ui/index.ts", 5, 1)]
        out = text(rows, [shop, repo("ledger")])
        self.assertIn("**shop** (30m)", out)    # by a file and a folder it changed that day
        self.assertIn("- ledger (30m)", out)    # by the open file's project
        self.assertIn("no project shown (9m)", out)  # every project has an index.ts

    def test_a_file_name_two_projects_changed_proves_nothing(self):
        one, two = repo("one", "add form"), repo("two", "add form")
        for r in (one, two):
            r.commits[0].files = [("form.py", 1, 0)]
        self.assertIn("no project shown (20m)", text([(20, "Code", "form.py — Untitled (Workspace)")], [one, two]))

    def test_editor_chats_are_named(self):
        out = text([(40, "Visual Studio Code", "Fetch staging service secrets — Untitled (Workspace)"), (30, "Claude", "Claude"),
                    (20, "Visual Studio Code", "Agents")])
        self.assertIn("- Fetch staging service secrets (Visual Studio Code, 40m)\n", out)
        self.assertIn("no project shown (50m)", out)

    def test_slack_is_one_line_without_peoples_names(self):
        out = text([(10, "Slack", "ops (Channel) - Acme - Slack"), (6, "Slack", "Ravi Kumar (DM) - Acme - Slack"),
                    (4, "Slack", "Threads - Acme - Slack"), (3, "Slack", "alerts (Channel) - Acme - Slack")])
        self.assertIn("- **Slack** (23m): #ops, #alerts\n", out)
        self.assertNotIn("Ravi", out)

    def test_travel_plans_are_left_out_unless_they_are_the_project(self):
        rows = [(20, "Claude", "Goa trip plan"), (20, CHROME, "Goa itinerary - Google Docs", "https://docs.google.com/document/d/1/edit")]
        self.assertNotIn("Goa", text(rows))
        self.assertIn("trip-planner (20m)", text([(20, "Code", "a.ts — trip-planner")], [repo("trip-planner")]))

    def test_tickets_share_a_line_and_their_prefix_is_not_a_client(self):
        jira = "https://acme.atlassian.net/browse/PAY-"
        rows = [(n, CHROME, f"[PAY-{n}] {t} - Jira", jira + str(n)) for n, t in ((9, "Refund button"), (8, "Tax rounding"), (7, "Slow export"))]
        self.assertIn("- **Tickets** (24m): PAY-9 Refund button, PAY-8 Tax rounding, PAY-7 Slow export\n", text(rows))

    def test_groups_get_the_fuller_name(self):
        rows = [(9, "Figma", f"Acorn and Oak Launch - {m}") for m in ("March", "April", "May")] + [(9, "Figma", "Launch party")]
        self.assertIn("- **Acorn and Oak Launch** (27m): April, March, May\n", text(rows).replace("March, April", "April, March"))

    def test_time_line_admits_what_is_unknown(self):
        out = text([(40, "Editor", "Budget"), (160, "Terminal", "zsh")])
        self.assertIn("- Budget (Editor, 40m)\n- Coding or AI chats with no project shown (2h 40m)\n", out)
        self.assertIn("Largest known parts: Budget (40m). The rest had no clear project", out)

    def test_merges_imports_and_empty_messages(self):
        rows = [(5, "Code", "x")]
        self.assertIn("Merged dark-mode\n", text(rows, [repo("m", "Merge pull request #8 from acme/feat/dark-mode")]))
        self.assertIn("2 small commits without a description\n", text(rows, [repo("m", "wip", "fix")]))
        big = repo("m", "initial")
        big.commits[0].files = [(f"f{i}.py", 500, 0) for i in range(400)]
        self.assertIn("Imported an existing codebase\n", text(rows, [big]))

    def test_long_lists_say_what_is_left_out(self):
        subjects = [f"add part {w}" for w in "one two three four five six seven eight".split()]
        self.assertIn("add part six; and 2 more commits\n", text([(5, "Code", "x")], [repo("m", *subjects)]))

    def test_titles_cannot_become_markdown_or_tags(self):
        out = build_plan(day((20, "Slack", "ops-india (Channel) - Acme"), (20, "Editor", "[[x]] <b>"))).render()
        self.assertIn(r"\#ops-india", out)
        self.assertIn(r"\[\[x\]\] \<b\>", out)
        self.assertIn("- **Slack** (20m): #ops-india", for_terminal(out))

    def test_without_titles_only_kinds_of_work_are_named(self):
        out = text([(20, "Zoom", "Harbor Cafe review"), (20, CHROME, "Secret plan - Google Docs",
                   "https://docs.google.com/document/d/1/edit")], include_titles=False)
        self.assertNotRegex(out, "Harbor|Secret")
        self.assertIn("Google Docs (20m)", out)


class WordingTests(unittest.TestCase):
    def plan(self):
        return build_plan(day((5, "Code", "x")), [repo("shop", "feat: add refund export to CSV", "fix: total wrong for 2 items"),
                                                  repo("site", "feat: new pricing page with yearly plans")])

    def test_only_commit_messages_are_sent(self):
        p = build_plan(day((30, CHROME, "Private client - Google Docs", "https://docs.google.com/document/d/1/edit")),
                       [repo("shop", "feat: add refund export to CSV", files=["secret_plan.py"])])
        self.assertIn("add refund export to CSV", p.prompt())
        for kept_back in ("client", "secret", "shop", "30m"):
            self.assertNotIn(kept_back, p.prompt())

    def test_nothing_to_reword_means_no_prompt(self):
        self.assertEqual(build_plan(day((30, "Editor", "plan"))).prompt(), "")
        self.assertEqual(build_plan(day((5, "Code", "x")), [repo("ios", "ios build", "safari bug again")]).prompt(), "")

    def test_a_bad_sentence_falls_back_and_a_good_one_stays(self):
        p = self.plan()
        out = p.render(p.check("1. Added a refund export to CSV and fixed totals for 3 items\n**2:** Built a new pricing page with yearly plans."))
        self.assertIn("**shop**: Add refund export to CSV; fix: total wrong for 2 items\n", out)
        self.assertIn("**site**: Built a new pricing page with yearly plans\n", out)

    def test_useless_replies_change_nothing(self):
        p = self.plan()
        for reply in ("", "Sure! Here you go.", "1:\n2:", "7: Added things", "{}"):
            self.assertEqual(p.render(p.check(reply)), p.render())

    def test_what_counts_as_faithful(self):
        said = ["add refund export to CSV", "bump stripe to 11.2"]
        self.assertTrue(faithful("Added a refund export to CSV and bumped Stripe to 11.2", said))
        for bad in ("Added a refund export to CSV and bumped Stripe to 11.3",          # number
                    "Added a refund export to CSV and bumped Stripe to 11.2 for Acme",  # name
                    "Added a refund export to CSV",                                     # half missing
                    "Improved the customer experience by streamlining financial operations"):
            self.assertFalse(faithful(bad, said), bad)
        self.assertFalse(faithful("Added reminders that were sent twice", ["fix: reminders sent twice"]))
        self.assertTrue(faithful("Fixed reminders being sent twice", ["fix: reminders sent twice"]))


if __name__ == "__main__":
    unittest.main()
