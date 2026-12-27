import os
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from daypaw.adapters.base import NO_BROWSER_AUTOMATION
from daypaw.adapters.macos import PRIVATE_TITLE, MacAdapter, parse_browser
from daypaw.config import Config, parse_config
from daypaw.gitwork import (find_git, for_report, make_runner, match_time, parse_reflog,
                            project_from_remote, RepoDay, cached_repos, discover_repos)
from daypaw.obsidian import render_note
from daypaw.report import build_day_report, format_digest
from daypaw.store import Store
from daypaw.tracker import Tracker
from daypaw.web import classify, clean_url
from tests.fakes import UTC, sample, ts

DAY = date(2026, 3, 2)
BASE = ts(2026, 3, 2, 9, 0, 0)


class SandboxTests(unittest.TestCase):
    def test_tests_never_see_the_real_home(self):
        self.assertIn("daypaw-tests-", os.path.expanduser("~"))


class UrlTests(unittest.TestCase):
    def test_clean_url_drops_query_fragment_and_credentials(self):
        self.assertEqual(clean_url("https://user:tok@Docs.Google.com/spreadsheets/d/abc/edit?gid=1#x"),
                         "https://docs.google.com/spreadsheets/d/abc/edit")
        self.assertEqual(clean_url("http://localhost:8080/app?token=1"), "http://localhost:8080/app")
        self.assertEqual(clean_url("file:///Users/me/secret.pdf"), "")
        self.assertEqual(clean_url("javascript:alert(1)"), "")
        self.assertEqual(clean_url("chrome://newtab/"), "chrome://newtab")

    def test_classify_google_and_dev_tools(self):
        cases = {
            ("Q4 Budget - Google Sheets", "https://docs.google.com/spreadsheets/d/1/edit"): ("Google Sheets", "Q4 Budget", None),
            ("Roadmap - Google Slides", "https://docs.google.com/presentation/d/1/edit"): ("Google Slides", "Roadmap", None),
            ("Inbox (4) - me@x.com - Gmail", "https://mail.google.com/mail/u/0/"): ("Gmail", "", None),
            ("Build · acme/shop", "https://github.com/acme/shop/actions/runs/5"): ("GitHub Actions", "Build · acme/shop", "acme/shop"),
            ("Fix login", "https://github.com/acme/shop/pull/12"): ("GitHub pull requests", "acme/shop #12", "acme/shop"),
            ("Pipeline", "https://gitlab.example.com/team/infra/eks/-/pipelines/991"): ("GitLab pipelines", "team/infra/eks pipeline #991", "team/infra/eks"),
            ("MR", "https://gitlab.com/team/app/-/merge_requests/7"): ("GitLab merge requests", "team/app !7", "team/app"),
            ("Board - Jira", "https://acme.atlassian.net/jira/software/projects/OPS/boards/3"): ("Jira boards", "Board", None),
            ("[OPS-42] Fix it - Jira", "https://acme.atlassian.net/browse/OPS-42"): ("Jira", "OPS-42 Fix it", None),
            ("Dev", "http://localhost:3000/"): ("Local dev servers", "localhost:3000", None),
            ("Some article", "https://example.org/a/b"): ("example.org", "Some article", None),
        }
        for (title, url), want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(classify(title, url), want)

    def test_classify_from_title_alone(self):
        self.assertEqual(classify("Hiring plan - Google Sheets - Google Chrome", "")[:2], ("Google Sheets", "Hiring plan"))
        self.assertEqual(classify("Random page", "")[0], "")


class BrowserAdapterTests(unittest.TestCase):
    def front(self, app):
        return lambda: f"/Applications/{app}.app/\n1\n\nSome tab\n"

    def test_reads_url_for_browsers_only(self):
        calls = []

        def browser(app):
            calls.append(app)
            return "ok\nhttps://github.com/acme/shop/pull/3?diff=split"

        s = MacAdapter(self.front("Google Chrome"), lambda: 1.0, browser).sample(BASE)
        self.assertEqual(s.url, "https://github.com/acme/shop/pull/3")
        s = MacAdapter(self.front("Notes"), lambda: 1.0, browser).sample(BASE)
        self.assertEqual((s.url, calls), ("", ["Google Chrome"]))

    def test_tab_title_fills_an_empty_window_title(self):
        front = lambda: "/Applications/Google Chrome.app/\n1|no-title\n\n\n"
        s = MacAdapter(front, lambda: 1.0, lambda app: "ok\nhttps://docs.google.com/x\nBudget - Google Sheets").sample(BASE)
        self.assertEqual((s.title, s.title_gap), ("Budget - Google Sheets", ""))

    def test_why_a_title_is_empty(self):
        from daypaw.adapters.macos import parse_output
        self.assertEqual(parse_output("/Applications/Finder.app/\n1|no-window\n\n\n")[3], "no-window")
        self.assertEqual(parse_output("/Applications/Slack.app/\n1|no-title\n\n\n")[3], "no-title")
        self.assertEqual(parse_output("/Applications/Code.app/\n1|\n\nmain.py\n")[1:4:2], ("main.py", ""))
        self.assertEqual(parse_output("/Applications/Code.app/\n1\n\n\n")[3], "no-title")

    def test_private_windows_hide_title_and_url(self):
        s = MacAdapter(self.front("Google Chrome"), lambda: 1.0, lambda app: "private").sample(BASE)
        self.assertEqual((s.title, s.url), (PRIVATE_TITLE, ""))

    def test_browser_permission_denied_is_reported(self):
        s = MacAdapter(self.front("Safari"), lambda: 1.0, lambda app: "denied").sample(BASE)
        self.assertIn(NO_BROWSER_AUTOMATION, s.problems)
        self.assertEqual(s.title, "Some tab")
        self.assertEqual(parse_browser(""), ("", False, False, ""))


class UrlStorageTests(unittest.TestCase):
    def test_url_change_splits_session_and_old_databases_migrate(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "old.db"
            import sqlite3
            c = sqlite3.connect(db)
            c.executescript("CREATE TABLE sessions (id INTEGER PRIMARY KEY, start_utc TEXT NOT NULL, "
                            "end_utc TEXT NOT NULL, app TEXT NOT NULL DEFAULT '', title TEXT NOT NULL "
                            "DEFAULT '', state TEXT NOT NULL);")
            c.execute("INSERT INTO sessions VALUES (1,'2026-03-02T09:00:00Z','2026-03-02T09:01:00Z','A','t','active')")
            c.commit()
            c.close()
            store = Store(db)
            self.assertEqual(store.all_sessions()[0].url, "")
            tr = Tracker(store, tz=UTC)
            for i, url in enumerate(["https://a.test/1", "https://a.test/1", "https://a.test/2"]):
                tr.observe(sample(BASE + 5 * i, app="Google Chrome", title="Same", url=url))
            rows = [(s.url, s.end - s.start) for s in store.all_sessions()[1:]]
            self.assertEqual(rows, [("https://a.test/1", 10), ("https://a.test/2", 0)])
            store.close()

    def test_keywords_match_urls(self):
        cfg = parse_config({"excluded_title_keywords": ["bank.example"]})
        self.assertTrue(cfg.is_excluded("Safari", "Statement", "https://bank.example/acct"))
        self.assertFalse(cfg.is_excluded("Safari", "Statement", "https://shop.example/"))


def git(repo, *args, when=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="Me", GIT_AUTHOR_EMAIL="me@example.com",
               GIT_COMMITTER_NAME="Me", GIT_COMMITTER_EMAIL="me@example.com")
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"@{when} +0000"
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True,
                          capture_output=True, text=True).stdout


@unittest.skipUnless(find_git(), "git not installed")
class GitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "code"
        self.repo = self.root / "shop-api"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "me@example.com")
        git(self.repo, "remote", "add", "origin", "https://x:secret@github.com/acme/shop-api.git")
        (self.repo / "a.py").write_text("one\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "Yesterday's work", when=BASE - 86400)
        (self.repo / "a.py").write_text("one\ntwo\nthree\n")
        git(self.repo, "commit", "-q", "-am", "Add checkout flow", when=BASE + 600)
        env_other = dict(os.environ, GIT_AUTHOR_NAME="Bob", GIT_AUTHOR_EMAIL="bob@example.com",
                         GIT_COMMITTER_NAME="Bob", GIT_COMMITTER_EMAIL="bob@example.com",
                         GIT_AUTHOR_DATE=f"@{BASE + 900} +0000", GIT_COMMITTER_DATE=f"@{BASE + 900} +0000")
        (self.repo / "b.py").write_text("bob\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "Bob's change"], env=env_other, check=True)
        git(self.repo, "checkout", "-q", "-b", "feature/pay")
        (self.repo / "c.py").write_text("wip\n")
        os.utime(self.repo / "c.py", (BASE + 3000, BASE + 3000))  # changed "today"
        (self.repo / "old.txt").write_text("stale\n")
        os.utime(self.repo / "old.txt", (BASE - 5 * 86400, BASE - 5 * 86400))
        (self.repo / "not_a_repo").mkdir()
        (self.root / "node_modules" / "dep").mkdir(parents=True)
        (self.root / "node_modules" / "dep" / ".git").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def report(self):
        s = Store(":memory:")
        s.open_session(BASE, BASE + 1800, "Code", "a.py — shop-api", "active")
        s.open_session(BASE + 1800, BASE + 2400, "Google Chrome", "PR", "active",
                       "https://github.com/acme/shop-api/pull/4")
        s.open_session(BASE + 2400, BASE + 2700, "Slack", "general", "active")
        return build_day_report(s, Config(), DAY, UTC)

    def test_discovery_skips_dependencies(self):
        self.assertEqual(discover_repos([str(self.root)]), [str(self.repo)])
        cache = Path(self.tmp.name) / "repos.json"
        self.assertEqual(cached_repos({"roots": [str(self.root)]}, cache), [str(self.repo)])
        self.assertTrue(cache.exists())

    def test_my_commits_branches_time_and_uncommitted(self):
        r = self.report()
        days = for_report(r, Config(), UTC, repos=[str(self.repo)], with_uncommitted=True)
        self.assertEqual(len(days), 1)
        d = days[0]
        self.assertEqual(d.project, "acme/shop-api")
        self.assertEqual([c.subject for c in d.commits], ["Add checkout flow"])  # not Bob's, not yesterday's
        c = d.commits[0]
        self.assertEqual((c.added, c.deleted, c.files[0][0]), (2, 0, "a.py"))
        self.assertIn(c.branch, ("main", "feature/pay"))
        self.assertEqual(d.seconds, 2400)  # editor window + the repo's pull request page, not Slack
        self.assertEqual(d.uncommitted, [("??", "c.py", 1, 0)])  # old.txt wasn't touched today

    def test_new_folder_counts_on_the_day_its_files_changed(self):
        deep = self.repo / "roles" / "editor"
        deep.mkdir(parents=True)
        (deep / "form.py").write_text("x\n")
        os.utime(deep / "form.py", (BASE + 3000, BASE + 3000))  # the folders themselves are dated now
        tool = self.repo / ".tool" / "skills"
        tool.mkdir(parents=True)
        (tool / "a.md").write_text("x\n")
        os.utime(tool / "a.md", (BASE + 3000, BASE + 3000))
        d = for_report(self.report(), Config(), UTC, repos=[str(self.repo)], with_uncommitted=True)[0]
        self.assertFalse([u for u in d.uncommitted if ".tool" in u[1]])
        self.assertIn(("??", "roles/editor/form.py", 1, 0), d.uncommitted)

    def test_note_and_prompt_include_coding(self):
        r = self.report()
        days = for_report(r, Config(), UTC, repos=[str(self.repo)])
        note = render_note(r, UTC, status="final", coding=days)
        self.assertIn("### Code", note)
        self.assertIn("**shop-api**", note)
        self.assertIn("Add checkout flow (+2 −0", note)
        self.assertIn("commits: 1", note)
        self.assertIn("### Docs, tools and pages", note)
        self.assertIn("**GitHub pull requests** 10m — acme/shop-api \\#4 (10m)", note)
        self.assertNotIn("secret", note)
        prompt = format_digest(r, UTC, coding=days)
        self.assertIn("Add checkout flow", prompt)
        self.assertNotIn("+2 −0", prompt)  # no line counts for the model to repeat
        self.assertIn("GitHub pull requests", prompt)

    def test_agent_checkpoints_and_clone_duplicates_are_left_out(self):
        tree = git(self.repo, "write-tree").strip()
        head = git(self.repo, "rev-parse", "HEAD").strip()
        env = dict(os.environ, GIT_AUTHOR_NAME="Me", GIT_AUTHOR_EMAIL="me@example.com",
                   GIT_COMMITTER_NAME="Me", GIT_COMMITTER_EMAIL="me@example.com",
                   GIT_AUTHOR_DATE=f"@{BASE + 1200} +0000", GIT_COMMITTER_DATE=f"@{BASE + 1200} +0000")
        cp = subprocess.run(["git", "-C", str(self.repo), "commit-tree", tree, "-p", head, "-m",
                             "Agent host session 1234 - turn 5"], env=env, check=True,
                            capture_output=True, text=True).stdout.strip()
        git(self.repo, "update-ref", "refs/agents/1234/turn-5", cp)
        git(self.repo, "checkout", "-q", "-b", "agent-checkpoint-on-branch")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Agent host session 99 - turn 1", when=BASE + 1300)
        clone = self.root / "shop-api-copy"
        subprocess.run(["git", "clone", "-q", "--no-local", str(self.repo), str(clone)], check=True)
        git(clone, "config", "user.email", "me@example.com")
        days = for_report(self.report(), Config(), UTC, repos=[str(self.repo), str(clone)])
        subjects = [c.subject for d in days for c in d.commits]
        self.assertEqual(subjects, ["Add checkout flow"])  # once, no checkpoints
        self.assertEqual(days[0].path, str(self.repo))  # the copy with the window time keeps it

    def test_excluded_keyword_hides_a_repository(self):
        cfg = parse_config({"excluded_title_keywords": ["shop-api"]})
        self.assertEqual(for_report(self.report(), cfg, UTC, repos=[str(self.repo)]), [])

    def test_git_cannot_go_online(self):
        run = make_runner(find_git())
        from daypaw.gitwork import GitError
        with self.assertRaises(GitError):
            run(str(self.repo), ["fetch", "origin"])


class GitParsingTests(unittest.TestCase):
    def test_project_from_remote(self):
        self.assertEqual(project_from_remote("git@gitlab.com:team/infra/eks.git"), "team/infra/eks")
        self.assertEqual(project_from_remote("https://u:tok@github.com/acme/x.git"), "acme/x")
        self.assertEqual(project_from_remote("/srv/repo.git"), "")

    def test_reflog(self):
        lines = "\n".join([
            f"HEAD@{{{BASE + 50}}}\x1fcheckout: moving from feature to main",
            f"HEAD@{{{BASE + 40}}}\x1frebase (finish): returning to refs/heads/feature",
            f"HEAD@{{{BASE + 30}}}\x1frebase (pick): x",
            f"HEAD@{{{BASE + 20}}}\x1fcheckout: moving from main to feature",
            f"HEAD@{{{BASE - 99999}}}\x1fcheckout: moving from a to old",
        ])
        branches, events = parse_reflog(lines, BASE, BASE + 86400)
        self.assertEqual(branches, ["feature", "main"])
        self.assertEqual(events, {"rebase": 1})

    def test_match_time_prefers_longest_name(self):
        a, b = RepoDay("/x/cni-ai-agent", "cni-ai-agent"), RepoDay("/x/cni-ai-agent-caching", "cni-ai-agent-caching")
        match_time([a, b], [(0, 100, "Code", "main.py — cni-ai-agent-caching", ""),
                            (100, 160, "Terminal", "cni-ai-agent — zsh", "")])
        self.assertEqual((a.seconds, b.seconds), (60, 100))


if __name__ == "__main__":
    unittest.main()
