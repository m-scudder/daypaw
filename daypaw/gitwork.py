"""Your coding work for a day, from local git repositories. Read-only, never online.

For each repository under the configured roots it reads:
- your commits whose author date falls on that day (message, branch, files, +/-),
- branch switches, rebases, merges and pulls from the reflog,
- uncommitted changes (today only),
- the time you spent on it: active windows whose title names the repository
  (editor, terminal) or browser pages of its GitHub/GitLab project.

Git is run with every network path closed: `protocol.allow=never` makes any
fetch fail, `GIT_NO_LAZY_FETCH` stops partial clones from downloading missing
objects, and fsmonitor, pagers, external diff and textconv programs are off.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import web

GIT_CANDIDATES = ("/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git")
SAFE_CONFIG = ["-c", "protocol.allow=never", "-c", "core.fsmonitor=false", "-c", "core.pager=cat",
               "-c", "diff.external=", "-c", "core.untrackedCache=false", "-c", "color.ui=false"]
SAFE_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_PAGER": "cat", "PAGER": "cat", "GIT_ASKPASS": "", "SSH_ASKPASS": "", "LC_ALL": "C"}
SKIP_DIRS = {"Library", "Applications", "Movies", "Music", "Pictures", "Public", "Downloads",
             "node_modules", "venv", "vendor", "build", "dist", "target", "__pycache__",
             "site-packages", "Pods", "DerivedData", "DayPaw Vault"}
CACHE_SECONDS = 6 * 3600
MIN_SECONDS = 120  # repositories with less matched time and no git activity are left out
GENERIC_NAMES = {"src", "app", "api", "web", "docs", "test", "tests", "main", "lib", "code",
                 "core", "data", "config", "infra", "scripts", "tools", "utils", "server"}

Runner = Callable[[str, list], str]  # (repo path, git args) -> stdout


class GitError(Exception):
    pass


def find_git() -> Optional[str]:
    for c in GIT_CANDIDATES:
        if os.path.exists(c):
            return c
    return None


def make_runner(git: str, timeout: float = 20.0) -> Runner:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(SAFE_ENV)

    def run(repo: str, args: list) -> str:
        try:
            res = subprocess.run([git, "-C", repo, *SAFE_CONFIG, "--no-pager", *args],
                                 capture_output=True, text=True, errors="replace",
                                 timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GitError(type(e).__name__) from None
        if res.returncode != 0:
            raise GitError(f"git exited with {res.returncode}")
        return res.stdout

    return run


# -- finding repositories ----------------------------------------------------

def discover_repos(roots: Iterable[str], max_depth: int = 4, skip: Iterable[str] = ()) -> list[str]:
    skip_names = SKIP_DIRS | set(skip)
    found: list[str] = []

    def walk(path: str, depth: int) -> None:
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            return
        if any(e.name == ".git" for e in entries):
            found.append(path)
            return  # don't descend into a repository (submodules, vendored copies)
        if depth >= max_depth:
            return
        for e in entries:
            if e.name.startswith(".") or e.name in skip_names:
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    walk(e.path, depth + 1)
            except OSError:
                continue

    for root in roots:
        r = os.path.expanduser(root)
        if os.path.isdir(r):
            walk(r, 0)
    return sorted(set(found))


def cached_repos(settings: dict, cache_path: Optional[Path], now: Optional[float] = None) -> list[str]:
    now = time.time() if now is None else now
    roots = [str(r) for r in settings.get("roots", ["~"])]
    depth = int(settings.get("max_depth", 4))
    key = {"roots": roots, "max_depth": depth, "skip": list(settings.get("skip_dirs", []))}
    if cache_path:
        try:
            data = json.loads(Path(cache_path).read_text(encoding="utf-8"))
            if data.get("key") == key and now - float(data.get("scanned", 0)) < CACHE_SECONDS:
                return list(data["repos"])
        except (OSError, ValueError, KeyError):
            pass
    repos = discover_repos(roots, depth, settings.get("skip_dirs", []))
    repos += [os.path.expanduser(p) for p in settings.get("extra_repos", []) if os.path.isdir(os.path.expanduser(p))]
    repos = sorted(set(repos))
    if cache_path:
        try:
            tmp = Path(cache_path).with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": key, "scanned": now, "repos": repos}), encoding="utf-8")
            os.replace(tmp, cache_path)
        except OSError:
            pass
    return repos


# -- one repository, one day -------------------------------------------------

@dataclass
class Commit:
    ts: int
    sha: str
    subject: str
    branch: str = ""
    files: list = field(default_factory=list)  # [(path, added, deleted)]

    @property
    def added(self) -> int:
        return sum(a for _, a, _ in self.files)

    @property
    def deleted(self) -> int:
        return sum(d for _, _, d in self.files)


@dataclass
class RepoDay:
    path: str
    name: str
    project: str = ""  # "group/repo" from the origin remote, for matching web pages
    commits: list = field(default_factory=list)
    branches: list = field(default_factory=list)  # branches checked out that day, in order
    events: dict = field(default_factory=dict)  # reflog kind -> count (rebase, merge, pull...)
    uncommitted: list = field(default_factory=list)  # [(status, path)]
    uncommitted_total: int = 0
    seconds: int = 0

    @property
    def active(self) -> bool:
        return bool(self.commits or self.branches or self.events or self.uncommitted) \
            or self.seconds >= MIN_SECONDS


_SCP = re.compile(r"^[\w.-]+@[\w.-]+:(.+)$")


def project_from_remote(url: str) -> str:
    """'group/sub/repo' from any remote URL; host and credentials are dropped."""
    url = (url or "").strip()
    m = _SCP.match(url)
    if m:
        path = m.group(1)
    elif re.match(r"^[a-z+]+://", url) and not url.startswith("file://"):
        path = re.sub(r"^[a-z+]+://[^/]*", "", url)
    else:
        return ""  # a local path: no hosted project to match
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return path if "/" in path else ""


def _num(text: str) -> int:
    return int(text) if text.isdigit() else 0


def parse_log(text: str) -> list[Commit]:
    commits = []
    for record in text.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        head, _, rest = record.partition("\n")
        parts = head.split("\x1f")
        if len(parts) < 5:
            continue
        sha, at, email, subject = parts[0], parts[2], parts[3], "\x1f".join(parts[4:])
        c = Commit(ts=_num(at), sha=parts[1], subject=subject.strip())
        c.email = email.strip().casefold()  # type: ignore[attr-defined]
        c.full = sha  # type: ignore[attr-defined]
        for line in rest.splitlines():
            cols = line.split("\t")
            if len(cols) == 3:
                c.files.append((cols[2], _num(cols[0]), _num(cols[1])))
        commits.append(c)
    return commits


_REF_TIME = re.compile(r"@\{(\d+)\}")


def parse_reflog(text: str, lo: int, hi: int) -> tuple[list, dict]:
    branches, events = [], {}
    for line in reversed(text.splitlines()):  # oldest first
        selector, _, action = line.partition("\x1f")
        m = _REF_TIME.search(selector)
        if not m or not (lo <= int(m.group(1)) < hi):
            continue
        head = action.split(":", 1)[0].strip()
        word = head.split()[0] if head else ""
        if word == "checkout":
            target = action.rsplit(" to ", 1)[-1].strip()
            if target and not re.fullmatch(r"[0-9a-f]{7,40}", target) and (not branches or branches[-1] != target):
                branches.append(target)
        elif word == "rebase":
            if "finish" in head or head == "rebase":
                events["rebase"] = events.get("rebase", 0) + 1
        elif word in ("merge", "pull", "reset", "cherry-pick", "revert"):
            events[word] = events.get(word, 0) + 1
    events.pop("commit", None)  # commits are listed in full already
    return branches, events


DEFAULT_IGNORE_SUBJECTS = (r"^Agent host session ", r"^WIP on ", r"^index on ", r"^untracked files on ")


def repo_day(repo: str, lo: int, hi: int, run: Runner, emails: Iterable[str] = (),
             with_uncommitted: bool = False,
             ignore_subjects: Iterable[str] = DEFAULT_IGNORE_SUBJECTS) -> RepoDay:
    rd = RepoDay(path=repo, name=os.path.basename(repo.rstrip("/")))
    try:
        rd.project = project_from_remote(run(repo, ["config", "--get", "remote.origin.url"]))
    except GitError:
        pass
    mine = {e.strip().casefold() for e in emails if e and e.strip()}
    try:
        mine.add(run(repo, ["config", "user.email"]).strip().casefold())
    except GitError:
        pass
    mine.discard("")
    if mine:
        try:
            # Real branches only: tools keep automatic checkpoints in other refs
            # (refs/agents/*, refs/stash...), which are not your commits.
            out = run(repo, ["log", "--branches", "--remotes", "--no-textconv", "--no-ext-diff", "--no-color", "--numstat",
                             "--no-renames", f"--since=@{lo}", "--date-order", "-n", "2000",
                             "--format=%x1e%H%x1f%h%x1f%at%x1f%ae%x1f%s"])
            ignore = [re.compile(p) for p in ignore_subjects]
            seen = set()
            commits = []
            for c in parse_log(out):
                if lo <= c.ts < hi and c.email in mine and c.full not in seen \
                        and not any(p.search(c.subject) for p in ignore):
                    seen.add(c.full)
                    commits.append(c)
            rd.commits = sorted(commits, key=lambda c: c.ts)
        except GitError:
            pass
    if rd.commits:
        try:
            names = run(repo, ["name-rev", "--name-only", "--refs=refs/heads/*",
                               *[c.full for c in rd.commits]]).splitlines()
            for c, n in zip(rd.commits, names):
                n = re.sub(r"[~^].*$", "", n.strip())
                c.branch = "" if n == "undefined" else n
        except GitError:
            pass
    try:
        out = run(repo, ["log", "-g", "--date=unix", "-n", "1000", "--format=%gd%x1f%gs", "HEAD"])
        rd.branches, rd.events = parse_reflog(out, lo, hi)
    except GitError:
        pass
    if with_uncommitted:
        rd.uncommitted = uncommitted_today(repo, lo, hi, run)
        rd.uncommitted_total = len(rd.uncommitted)
    return rd


MAX_NEW_FILES = 300  # a new folder with more files than this stays one entry


def _new_folder_files(repo: str, folder: str, run: Runner) -> list:
    """git lists a new folder as one entry; these are the files in it (ignored ones left out)."""
    try:
        files = [f for f in run(repo, ["ls-files", "--others", "--exclude-standard", "-z", "--", folder]).split("\0") if f]
    except GitError:
        return [folder]
    # .claude/, .vscode/ and the like are put there by tools; .github/ is written by hand
    files = [f for f in files if not any(p.startswith(".") and p != ".github" for p in f.split("/")[:-1])]
    return files if len(files) <= MAX_NEW_FILES else [folder]


def uncommitted_today(repo: str, lo: int, hi: int, run: Runner) -> list:
    """[(status, path, added, deleted)] for uncommitted files changed during [lo, hi)."""
    try:
        lines = [l for l in run(repo, ["status", "--porcelain=v1", "--untracked-files=normal"]).splitlines() if l.strip()]
    except GitError:
        return []
    if not lines:
        return []
    stats = {}
    try:
        for line in run(repo, ["diff", "HEAD", "--numstat", "--no-textconv", "--no-ext-diff", "--no-renames"]).splitlines():
            cols = line.split("\t")
            if len(cols) == 3:
                stats[cols[2]] = (_num(cols[0]), _num(cols[1]))
    except GitError:
        pass
    entries = []
    for l in lines:
        status, path = (l[:2].strip() or "?"), l[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if status == "??" and path.endswith("/"):
            entries += [(status, f) for f in _new_folder_files(repo, path, run)]
        else:
            entries.append((status, path))
    out = []
    for status, path in entries:
        try:
            mtime = os.stat(os.path.join(repo, path)).st_mtime
        except OSError:
            mtime = hi - 1 if status == "D" else 0  # deleted files can't be dated; count them
        if not (lo <= mtime < hi):
            continue
        added, deleted = stats.get(path, (0, 0))
        if status == "??" and not path.endswith("/"):
            try:
                with open(os.path.join(repo, path), "rb") as f:
                    added = sum(1 for _ in f) if os.path.getsize(os.path.join(repo, path)) < 2_000_000 else 0
            except OSError:
                pass
        out.append((status, path, added, deleted))
    return sorted(out, key=lambda x: -(x[2] + x[3]))


# -- time per repository from window titles and pages -----------------------

def _name_pattern(name: str):
    """'money-smart-arcade' also matches a page called 'Money Smart Arcade'."""
    parts = [re.escape(p) for p in re.split(r"[-_. ]+", name.casefold()) if p]
    return re.compile(r"(?<![\w-])" + r"[-_. ]".join(parts) + r"(?![\w-])")


PROJECT = "project:"  # how a window's project folder is stored, in place of a page address


class ProjectFinder:
    """File path -> 'project:<repository folder>', from the list of repositories the export
    keeps. Reads that list only, never the folders themselves."""

    def __init__(self, cache_path: Path):
        self.path, self._stamp, self._repos = Path(cache_path), None, []

    def __call__(self, file: str) -> str:
        try:
            stamp = self.path.stat().st_mtime_ns
            if stamp != self._stamp:
                repos = json.loads(self.path.read_text(encoding="utf-8"))["repos"]
                self._repos = sorted((str(r).rstrip("/") for r in repos), key=len, reverse=True)
                self._stamp = stamp
        except (OSError, ValueError, KeyError, TypeError):
            pass  # keep the last good list
        return next((PROJECT + r for r in self._repos if file == r or file.startswith(r + "/")), "")


_EDITORS = {"code", "visual studio code", "code - insiders", "cursor", "windsurf", "zed", "xcode", "android studio",
            "intellij idea", "pycharm", "webstorm", "goland", "sublime text", "vim", "neovim"}
_TERMINALS = {"terminal", "iterm2", "iterm", "warp", "ghostty", "kitty", "alacritty", "wezterm",
              "windowsterminal", "powershell"}
# Every project has these, so they don't say which one a window shows.
_ANY_PROJECT = re.compile(r"^(?:readme|index|main|app|__init__|setup|conftest|config|settings|package|package-lock"
                          r"|dockerfile|makefile|requirements|pyproject|tsconfig|changelog|license|\.\w+)(?:\.\w+)*$", re.I)


def app_key(app: str) -> str:
    return (app or "").strip().casefold().removesuffix(".exe").removesuffix(".app")


def _names_in(repos: list) -> tuple:
    """({file name: repo}, {folder name: repo}) for names only one repository touched."""
    files: dict = {}
    folders: dict = {}
    for r in repos:
        for path in [f[0] for c in r.commits for f in c.files] + [u[1] for u in r.uncommitted]:
            *parents, name = path.strip("/").split("/")
            if not _ANY_PROJECT.match(name):
                files.setdefault(name.casefold(), {})[id(r)] = r
            for p in parents:
                if len(p) >= 3 and p.casefold() not in GENERIC_NAMES:
                    folders.setdefault(p.casefold(), {})[id(r)] = r
    return tuple({k: next(iter(v.values())) for k, v in d.items() if len(v) == 1} for d in (files, folders))


def owner_finder(repos: list[RepoDay]) -> Callable:
    """(app, title, url) -> the repository that window belongs to (the longest name that matches), or None."""
    named = sorted((r for r in repos if len(r.name) >= 3 and r.name.casefold() not in GENERIC_NAMES),
                   key=lambda r: -len(r.name))
    patterns = [(r, _name_pattern(r.name)) for r in named]
    by_project = {r.project.casefold(): r for r in repos if r.project}
    by_path = {r.path.rstrip("/"): r for r in repos}
    files, folders = _names_in(repos)

    def owner(app: str, title: str, url: str = "") -> Optional[RepoDay]:
        if (url or "").startswith(PROJECT):
            return by_path.get(url[len(PROJECT):])
        if url and web.is_browser(app):
            _, _, project = web.classify(title, url)
            if project:
                hit = by_project.get(project.casefold())
                if hit is not None:
                    return hit
                tail = project.rsplit("/", 1)[-1].casefold()
                hit = next((r for r in named if r.name.casefold() == tail), None)
                if hit is not None:
                    return hit
        t = (title or "").casefold()
        hit = next((r for r, p in patterns if p.search(t)), None)
        if hit is None and t:  # "ctd.yaml — Untitled (Workspace)", "control-plane — -zsh"
            first = re.split(r"\s+[—–-]\s+| \(", t, maxsplit=1)[0].strip()
            names = files if app_key(app) in _EDITORS else folders if app_key(app) in _TERMINALS else {}
            hit = names.get(first)
        return hit

    return owner


def match_time(repos: list[RepoDay], segments: Iterable[tuple]) -> None:
    """Credit each active stretch to at most one repository."""
    owner = owner_finder(repos)
    for a, b, app, title, url in segments:
        hit = owner(app, title, url)
        if hit is not None:
            hit.seconds += b - a


def for_report(r, config, tz=None, *, cache_path: Optional[Path] = None,
               with_uncommitted: bool = False, run: Optional[Runner] = None,
               repos: Optional[list[str]] = None, days: int = 1) -> list[RepoDay]:
    """Coding work for a DayReport's day (or `days` days from it). Exclusions apply: a repository whose path or
    name matches an excluded title keyword is left out."""
    from .timeutil import day_bounds

    lo, hi = day_bounds(r.day, tz)[0], day_bounds(r.day + timedelta(days=days - 1), tz)[1]
    try:
        found = collect(config.git, lo, hi, r.segments, run=run, cache_path=cache_path,
                       with_uncommitted=with_uncommitted, repos=repos)
    except Exception:
        return []
    keys = config.excluded_title_keywords
    return [d for d in found if not any(k in d.path.casefold() or k in d.project.casefold() for k in keys)]


def collect(settings: dict, lo: int, hi: int, segments: list, *, run: Optional[Runner] = None,
            cache_path: Optional[Path] = None, with_uncommitted: bool = False,
            repos: Optional[list[str]] = None) -> list[RepoDay]:
    """The day's coding work, busiest repositories first. [] when git isn't available."""
    if not settings.get("enabled", True):
        return []
    if run is None:
        git = find_git()
        if not git:
            return []
        run = make_runner(git)
    paths = repos if repos is not None else cached_repos(settings, cache_path)
    emails = settings.get("author_emails", [])
    ignore = list(DEFAULT_IGNORE_SUBJECTS) + list(settings.get("ignore_commit_subjects", []))
    # Mostly waiting for git, so ask about several repositories at once.
    with ThreadPoolExecutor(max_workers=8) as pool:
        days = list(pool.map(lambda p: repo_day(p, lo, hi, run, emails, with_uncommitted, ignore), paths))
    match_time(days, segments)
    # Several clones of one project share commits: list each commit once, in the
    # copy you spent the most time in.
    seen: set = set()
    for d in sorted(days, key=lambda d: (-d.seconds, len(d.path))):
        d.commits = [c for c in d.commits if c.full not in seen]
        seen.update(c.full for c in d.commits)
    active = [d for d in days if d.active]
    return sorted(active, key=lambda d: (-(len(d.commits) + len(d.uncommitted)), -d.seconds,
                                         d.name.casefold()))
