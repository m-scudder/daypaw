"""Browser pages: clean addresses and sort them into services.

`clean_url` keeps only scheme, host and path: query strings and fragments
(where tokens, search terms and session ids live) and any user:password are
dropped before anything is stored.

`classify(title, url)` turns a page into (service, item, repo):
  service  e.g. "Google Sheets", "GitHub Actions", "GitLab pipelines", "Jira"
  item     what it was: the document name, "org/repo #12", an issue key...
  repo     "org/repo" for GitHub/GitLab pages, so coding time can be matched
It works from the address when there is one and falls back to the window title.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlsplit  # parsing only; no network

MAX_URL = 300

BROWSER_APPS = frozenset({
    "google chrome", "google chrome beta", "chromium", "brave browser", "microsoft edge",
    "vivaldi", "arc", "safari", "safari technology preview", "firefox", "opera",
    "chrome", "msedge", "brave",
})

_TITLE_SUFFIXES = [
    (" - Google Sheets", "Google Sheets"), (" - Google Docs", "Google Docs"),
    (" - Google Slides", "Google Slides"), (" - Google Forms", "Google Forms"),
    (" - Google Drive", "Google Drive"), (" - Google Calendar", "Google Calendar"),
    (" - Jira", "Jira"), (" - Confluence", "Confluence"), (" - YouTube", "YouTube"),
    (" - Stack Overflow", "Stack Overflow"), (" · GitHub", "GitHub"), (" · GitLab", "GitLab"),
    (" - Figma", "Figma"), (" | Notion", "Notion"), (" - Notion", "Notion"),
]
_BROWSER_SUFFIX = re.compile(
    r"\s+[-–—]\s+(Google Chrome|Chromium|Brave|Microsoft Edge|Safari|Arc|Firefox|Mozilla Firefox)"
    r"(\s+[-–—]\s+.*)?$")
_JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d+)\b")
_GH_SKIP = {"settings", "notifications", "orgs", "marketplace", "explore", "topics", "login",
            "sessions", "search", "pulls", "issues", "new", "codespaces", "features", "about"}


def clean_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme in ("http", "https"):
        host = (parts.hostname or "").lower()
        if not host:
            return ""
        port = f":{parts.port}" if parts.port and host in ("localhost", "127.0.0.1") else ""
        return f"{scheme}://{host}{port}{parts.path}"[:MAX_URL]
    if scheme in ("chrome", "edge", "brave", "about", "arc"):
        return f"{scheme}://{parts.netloc}"[:MAX_URL]
    return ""  # file:, data:, javascript: ... nothing useful and possibly private


def is_browser(app: str) -> bool:
    a = (app or "").strip().casefold()
    for suffix in (".exe", ".app"):
        if a.endswith(suffix):
            a = a[: -len(suffix)]
    return a in BROWSER_APPS


# Sites that are personal for nearly everyone. They stay in the local note but are
# not given to the model. Mixed-use sites (YouTube, Amazon's AWS) are not listed.
_PERSONAL = re.compile(
    r"(?:^|\.)(?:booking|airbnb|expedia|hotels|agoda|tripadvisor|skyscanner|makemytrip|goibibo|cleartrip|kayak|vrbo"
    r"|netflix|primevideo|hotstar|disneyplus|hulu|max|spotify|twitch|crunchyroll|sonyliv|zee5|jiosaavn"
    r"|flipkart|myntra|ebay|etsy|aliexpress|swiggy|zomato|blinkit|ubereats|doordash|bookmyshow"
    r"|instagram|facebook|tiktok|snapchat|pinterest|tinder|bumble|hinge)\.(?:com|in|co|co\.uk|co\.in)$")
_PERSONAL_PAGE = re.compile(r"^private (?:window|page)$|\b(?:time off|leave balance|manage leave|payslips?|job search)\b", re.I)


def is_personal(title: str, url: str = "") -> bool:
    host = (urlsplit(url).hostname or "") if url else ""
    return bool(_PERSONAL.search(host) or _PERSONAL_PAGE.search(title or ""))


def page_title(title: str) -> str:
    return _BROWSER_SUFFIX.sub("", (title or "").strip())


def _strip_suffix(title: str, suffix: str) -> str:
    return title[: -len(suffix)].strip() if title.endswith(suffix) else title


def _from_title(title: str) -> tuple[str, str, Optional[str]]:
    for suffix, service in _TITLE_SUFFIXES:
        if title.endswith(suffix):
            item = _strip_suffix(title, suffix)
            if service == "Jira":
                key = _JIRA_KEY.search(item)
                return service, key.group(1) + " " + item.replace(key.group(1), "").strip(" []-:") if key else item, None
            return service, item, None
    return "", title, None


def _github(path: list[str], title: str) -> tuple[str, str, Optional[str]]:
    if len(path) < 2 or path[0] in _GH_SKIP:
        return "GitHub", page_title_item(title, " · GitHub"), None
    repo = f"{path[0]}/{path[1]}"
    rest = path[2:]
    kind = rest[0] if rest else ""
    if kind == "actions":
        return "GitHub Actions", page_title_item(title, " · GitHub") or repo, repo
    if kind == "pull" and len(rest) > 1:
        return "GitHub pull requests", f"{repo} #{rest[1]}", repo
    if kind == "issues" and len(rest) > 1:
        return "GitHub issues", f"{repo} #{rest[1]}", repo
    if kind in ("commit", "commits", "compare", "tree", "blob", "releases", "pulls", "issues", "wiki"):
        return "GitHub", f"{repo} ({kind})", repo
    return "GitHub", repo, repo


def _gitlab(path: list[str], title: str) -> tuple[str, str, Optional[str]]:
    if "-" in path:
        i = path.index("-")
        project = "/".join(path[:i])
        rest = path[i + 1:]
    else:
        project, rest = "/".join(path), []
    kind = rest[0] if rest else ""
    num = rest[1] if len(rest) > 1 else ""
    if not project:
        return "GitLab", page_title_item(title, " · GitLab"), None
    if kind in ("pipelines", "jobs"):
        label = f"{project} {kind[:-1]} #{num}" if num.isdigit() else f"{project} {kind}"
        return "GitLab pipelines", label, project
    if kind == "merge_requests":
        return "GitLab merge requests", f"{project} !{num}" if num else project, project
    if kind == "issues":
        return "GitLab issues", f"{project} #{num}" if num else project, project
    if kind in ("tree", "blob", "commits", "commit", "compare", "tags", "releases"):
        return "GitLab", f"{project} ({kind})", project
    return "GitLab", project, project


def page_title_item(title: str, suffix: str) -> str:
    return _strip_suffix(page_title(title), suffix)


def classify(title: str, url: str = "") -> tuple[str, str, Optional[str]]:
    """(service, item, repo) for a browser page."""
    t = page_title(title)
    if not url:
        return _from_title(t)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme in ("chrome", "edge", "brave", "about", "arc"):
        return "Browser pages", parts.netloc or parts.scheme, None
    path = [p for p in parts.path.split("/") if p]
    bare = host[4:] if host.startswith("www.") else host

    if bare == "docs.google.com" and path:
        kinds = {"spreadsheets": ("Google Sheets", " - Google Sheets"),
                 "document": ("Google Docs", " - Google Docs"),
                 "presentation": ("Google Slides", " - Google Slides"),
                 "forms": ("Google Forms", " - Google Forms")}
        if path[0] in kinds:
            service, suffix = kinds[path[0]]
            return service, _strip_suffix(t, suffix), None
    simple = {
        "drive.google.com": "Google Drive", "mail.google.com": "Gmail",
        "calendar.google.com": "Google Calendar", "meet.google.com": "Google Meet",
        "youtube.com": "YouTube", "m.youtube.com": "YouTube", "stackoverflow.com": "Stack Overflow",
        "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "claude.ai": "Claude",
        "gemini.google.com": "Gemini", "figma.com": "Figma", "notion.so": "Notion",
        "app.slack.com": "Slack", "teams.microsoft.com": "Microsoft Teams",
        "outlook.office.com": "Outlook", "outlook.live.com": "Outlook",
    }
    if bare in simple:
        service = simple[bare]
        if service in ("Gmail", "Outlook"):
            return service, "", None  # inbox titles hold addresses and subjects
        for suffix, _ in _TITLE_SUFFIXES:
            t = _strip_suffix(t, suffix)
        return service, t, None
    if bare == "github.com":
        return _github(path, title)
    if "gitlab" in host:
        return _gitlab(path, title)
    if host.endswith(".atlassian.net") or host.startswith("jira.") or ".jira." in host:
        if path and path[0] == "wiki":
            return "Confluence", _strip_suffix(t, " - Confluence"), None
        key = _JIRA_KEY.search(parts.path) or _JIRA_KEY.search(t)
        if any(p in ("boards", "board", "RapidBoard.jspa") for p in path):
            return "Jira boards", _strip_suffix(t, " - Jira"), None
        if key:
            rest = _strip_suffix(t, " - Jira").replace(key.group(1), "").strip(" []-:|·")
            return "Jira", f"{key.group(1)} {rest}".strip(), None
        return "Jira", _strip_suffix(t, " - Jira"), None
    if host.startswith("confluence.") or ".confluence." in host:
        return "Confluence", _strip_suffix(t, " - Confluence"), None
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost") or host.endswith(".test"):
        return "Local dev servers", f"{host}{':' + str(parts.port) if parts.port else ''}", None
    if any(w in host for w in ("jenkins", "circleci", "buildkite", "argocd", "argo-cd", "travis-ci")):
        return "CI/CD", f"{bare}: {t}" if t else bare, None
    service, item, _ = _from_title(t)
    return (service or bare), item, None
