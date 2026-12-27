"""Daily reports in local time: `today`, the privacy-filtered digest, and the
prompt used for the local LLM summary. Exclusions are re-checked here, so
anything excluded after it was recorded is still never printed."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Optional

from . import privacy, timeutil, web
from .config import Config
from .models import IDLE
from .store import Store
from .timeutil import format_duration

FOCUS_JOIN_SECONDS = 60  # same-app stretches this close together count as one block
TITLE_WIDTH = 72
TIMELINE_MIN_SECONDS = 120  # shorter stretches are left out of the timeline
TIMELINE_MAX_ROWS = 40


@dataclass
class DayReport:
    day: date
    active_seconds: int = 0
    idle_seconds: int = 0
    by_app: list = field(default_factory=list)  # [(app, seconds)]
    by_title: list = field(default_factory=list)  # [(app, title, seconds)]
    first_active: Optional[int] = None
    last_active: Optional[int] = None
    focus_blocks: list = field(default_factory=list)  # [(app, start, end)]
    hourly: dict = field(default_factory=dict)  # local hour -> active seconds
    switches: int = 0  # changes of app between consecutive active stretches
    titled_seconds: int = 0  # active time that has a window title
    timeline: list = field(default_factory=list)  # [(start, end, app, main title)] in order
    segments: list = field(default_factory=list)  # [(start, end, app, title, url)] active, not excluded
    web: list = field(default_factory=list)  # [(service, seconds, [(item, seconds)])] browser time


def build_day_report(store: Store, config: Config, day: date, tz=None) -> DayReport:
    lo, hi = timeutil.day_bounds(day, tz)
    report = DayReport(day=day)
    app_totals: dict = defaultdict(int)
    title_totals: dict = defaultdict(int)
    hourly: dict = defaultdict(int)
    segments = []

    for s in store.sessions_between(lo, hi):
        a, b = max(s.start, lo), min(s.end, hi)
        if b <= a:
            continue
        if s.state == IDLE:
            report.idle_seconds += b - a
            continue
        if config.is_excluded(s.app, s.title, s.url):
            continue
        title, url = privacy.clean(s.app, s.title, s.url)
        d = b - a
        report.active_seconds += d
        app_totals[s.app] += d
        title_totals[(s.app, title)] += d
        if title:
            report.titled_seconds += d
        segments.append((a, b, s.app, title))
        report.segments.append((a, b, s.app, title, url))
        report.first_active = a if report.first_active is None else min(report.first_active, a)
        report.last_active = b if report.last_active is None else max(report.last_active, b)
        t = a
        while t < b:
            boundary = min(b, timeutil.next_local_hour(t, tz))
            hourly[timeutil.to_local(t, tz).hour] += boundary - t
            t = boundary

    report.by_app = sorted(app_totals.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
    report.by_title = sorted(
        ((app, title, secs) for (app, title), secs in title_totals.items()),
        key=lambda x: (-x[2], x[0].casefold(), x[1].casefold()),
    )
    report.hourly = dict(sorted(hourly.items()))
    report.web = web_breakdown(report.segments)

    blocks: list = []  # [app, start, end, {title: seconds}]
    for a, b, app, title in sorted(segments):
        if blocks and blocks[-1][0] == app and a - blocks[-1][2] <= FOCUS_JOIN_SECONDS:
            blocks[-1][2] = max(blocks[-1][2], b)
        else:
            if blocks and blocks[-1][0] != app:
                report.switches += 1
            blocks.append([app, a, b, defaultdict(int)])
        blocks[-1][3][title] += b - a
    report.focus_blocks = sorted(
        ((app, a, b) for app, a, b, _ in blocks), key=lambda x: -(x[2] - x[1]))[:5]
    report.timeline = [
        (a, b, app, max(titles.items(), key=lambda kv: (kv[1], bool(kv[0])))[0])
        for app, a, b, titles in blocks
        if b - a >= TIMELINE_MIN_SECONDS
    ]
    return report


def web_breakdown(segments) -> list:
    """Browser time per service (Google Sheets, GitHub Actions, Jira...) and per item."""
    services: dict = defaultdict(lambda: defaultdict(int))
    for a, b, app, title, url in segments:
        if not web.is_browser(app):
            continue
        service, item, _ = web.classify(title, url)
        services[service or "Other pages"][item or ""] += b - a
    out = []
    for service, items in services.items():
        total = sum(items.values())
        if service == "Other pages" and not any(items):
            service = "Pages without details"
        ranked = sorted(((i, s) for i, s in items.items() if i), key=lambda x: (-x[1], x[0].casefold()))
        out.append((service, total, ranked))
    return sorted(out, key=lambda x: (-x[1], x[0].casefold()))


def _clip(text: str, width: int = TITLE_WIDTH) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[: width - 1] + "…"


def _pct(part: int, whole: int) -> str:
    return f"{(100.0 * part / whole):5.1f}%" if whole else "  0.0%"


def _clock(ts: Optional[int], tz) -> str:
    return timeutil.to_local(ts, tz).strftime("%H:%M") if ts is not None else "--:--"


def format_today(r: DayReport, tz=None, max_titles: int = 20) -> str:
    lines = [
        f"DayPaw · {r.day.strftime('%A %d %b %Y')} (local time)",
        f"Active {format_duration(r.active_seconds)} · Idle {format_duration(r.idle_seconds)}"
        f" · First {_clock(r.first_active, tz)} · Last {_clock(r.last_active, tz)}",
    ]
    if not r.active_seconds:
        lines.append("")
        lines.append("No active time recorded for this day.")
        return "\n".join(lines)

    lines += ["", "Active time by app"]
    for app, secs in r.by_app:
        lines.append(f"  {format_duration(secs):>8}  {_pct(secs, r.active_seconds)}  {_clip(app, 50)}")

    shown = r.by_title if max_titles <= 0 else r.by_title[:max_titles]
    lines += ["", "Active time by app and title"]
    for app, title, secs in shown:
        label = f"{_clip(app, 30)} — {_clip(title) if title else '(no title)'}"
        lines.append(f"  {format_duration(secs):>8}  {label}")
    hidden = len(r.by_title) - len(shown)
    if hidden > 0:
        lines.append(f"  … {hidden} more (use --all)")
    return "\n".join(lines)


def title_coverage(r: DayReport) -> int:
    """Percent of active time that has a window title (0-100)."""
    return round(100 * r.titled_seconds / r.active_seconds) if r.active_seconds else 0


def _home(path: str) -> str:
    import os

    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def areas(paths, limit: int = 3) -> list:
    """The folders most of these files are in: ['src/handlers', 'tests/unit']."""
    counts: dict = defaultdict(int)
    for p in paths:
        parts = p.strip("/").split("/")
        counts["/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) == 2 else "(top level)")] += 1
    return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def short_files(items, limit: int = 4) -> str:
    """'eks_handler.py +69, remediation_executor.py +18 −1, +3 more' from (path, added, deleted)."""
    out = []
    for path, a, d in items[:limit]:
        name = path.rstrip("/").rsplit("/", 1)[-1] + ("/" if path.endswith("/") else "")
        out.append(f"{name} +{a}" + (f" −{d}" if d else ""))
    if len(items) > limit:
        out.append(f"+{len(items) - limit} more")
    return ", ".join(out)


def big_snapshot(c) -> bool:
    """A commit that adds a whole tree (imports, vendoring): not a day's typing."""
    return len(c.files) > 150 and c.deleted == 0


def coding_lines(coding, tz=None, include_titles: bool = True) -> list:
    """Plain-text work log for the model: one block per repository."""
    lines = []
    for d in coding:
        head = d.name + (f" ({d.project})" if d.project and include_titles else "")
        meta = []
        if d.seconds:
            meta.append(f"{format_duration(d.seconds)} in its windows")
        if d.branches:
            meta.append("on branch " + " then ".join(d.branches[-3:]))
        lines.append(f"- {head}" + (f" — {', '.join(meta)}" if meta else ""))
        for c in d.commits:
            tag = " (bulk import of an existing tree)" if big_snapshot(c) else ""
            lines.append(f"    committed {_clock(c.ts, tz)}: {c.subject} "
                         f"(in {', '.join(areas([f[0] for f in c.files]))}){tag}")
        if d.uncommitted:
            names = [u[1].rstrip("/").rsplit("/", 1)[-1] for u in d.uncommitted[:8]]
            lines.append("    not committed yet, changed today (file names, for you to turn into "
                         "what is being built): " + ", ".join(names))
        if d.events:
            lines.append("    git: " + ", ".join(f"{n} {k}" for k, n in sorted(d.events.items())))
    return lines


def web_lines(r: DayReport, include_titles: bool = True, min_seconds: int = 30) -> list:
    lines = []
    for service, secs, items in r.web:
        if secs < min_seconds:
            continue
        shown = [(i, t) for i, t in items if t >= min_seconds][:6] if include_titles else []
        what = "; ".join(f"{_clip(i, 60)} ({format_duration(t)})" for i, t in shown)
        lines.append(f"- {service}: {format_duration(secs)}" + (f" — {what}" if what else ""))
    return lines


def format_digest(r: DayReport, tz=None, include_titles: bool = True, max_titles: int = 40,
                  coding=None) -> str:
    """The day's facts for the model (or for pasting anywhere). Exclusions applied,
    and pages on personal sites left out."""
    personal = [s for s in r.segments if web.is_browser(s[2]) and web.is_personal(s[3], s[4])]
    if personal:
        hidden = {(s[2], s[3]) for s in personal}
        r = replace(r, web=web_breakdown([s for s in r.segments if s not in personal]),
                    timeline=[x for x in r.timeline if (x[2], x[3]) not in hidden])
    lines = [
        f"Date: {r.day.isoformat()} ({r.day.strftime('%A')}), times are local",
        f"Active {format_duration(r.active_seconds)}, idle {format_duration(r.idle_seconds)}, "
        f"from {_clock(r.first_active, tz)} to {_clock(r.last_active, tz)}",
    ]
    if include_titles:
        lines.append(f"Window titles known for {title_coverage(r)}% of active time")
    if coding:
        lines += ["", "CODE (from local git; commits are what was finished, 'not committed yet' is work in progress):"]
        lines += coding_lines(coding, tz, include_titles)
    pages = web_lines(r, include_titles)
    if pages:
        lines += ["", "BROWSER (time per site or tool, with the documents, pages, PRs or pipelines opened):"]
        lines += pages
    titled = [x for x in r.by_title if x[1] and not web_is_browser(x[0]) and x[2] >= 30]
    if include_titles and titled:
        lines += ["", "OTHER WINDOWS (app — title: time):"]
        for app, title, secs in titled[:max_titles]:
            lines.append(f"- {app} — {_clip(title)}: {format_duration(secs)}")
    lines += ["", "TIME PER APP: " + ", ".join(f"{a} {format_duration(t)}" for a, t in r.by_app[:8])]
    if r.timeline:
        lines += ["", "TIMELINE (stretches of 2 min or more):"]
        rows = r.timeline
        if len(rows) > TIMELINE_MAX_ROWS:
            keep = set(sorted(rows, key=lambda x: -(x[1] - x[0]))[:TIMELINE_MAX_ROWS])
            rows = [x for x in rows if x in keep]
        for a, b, app, title in rows:
            what = f" — {_clip(title)}" if include_titles and title else ""
            lines.append(f"- {_clock(a, tz)}–{_clock(b, tz)} {app}{what}")
    return "\n".join(lines)


def web_is_browser(app: str) -> bool:
    return web.is_browser(app)


SYSTEM_PROMPT = (
    "You turn one day of recorded computer activity into a short, factual work update for the "
    "person who did the work, like a standup note they could paste to their team. "
    "Every statement must come from the data: commit messages, repository names, document and "
    "page titles, pipelines, pull requests, issues. Never describe what was done inside an app "
    "(\"brainstorming\", \"debugging\", \"reviewing\") unless a title or commit says so. "
    "Write about features and outcomes in plain words for a colleague, without commit prefixes "
    "like \"feat:\" or \"fix(x):\". Never mention file names, file paths, "
    "line counts, commit hashes or branch names. No advice, no productivity commentary, no filler."
)

SUMMARY_TEMPLATE = """**Done**
- <finished work, one line each>

**In progress**
- <unfinished work, one line each>

**Also worked on**
- <document, sheet, slide deck, PR/MR, pipeline, issue or meeting> (<time>)

**Time:** <one line>"""


def build_summary_prompt(r: DayReport, tz=None, include_titles: bool = True, coding=None) -> str:
    missing = ""
    if include_titles and title_coverage(r) < 20:
        missing = ("- Window titles are missing for most of the day: add \"(details limited: few "
                   "window titles recorded)\" to the Time line and don't guess what was done in apps.\n")
    return (
        "Here is what DayPaw recorded for my day.\n\n"
        f"{format_digest(r, tz, include_titles=include_titles, coding=coding)}\n\n"
        "Write my work update in exactly this format:\n\n"
        f"{SUMMARY_TEMPLATE}\n\n"
        "Rules:\n"
        "- Done: from the CODE commits. Group related commits into one line, start with the "
        "project name in bold, then what changed in plain words. Skip bulk imports.\n"
        "- In progress: one line per project with uncommitted changes: project name in bold, "
        "then the feature or area being worked on, worked out from the file names. Don't list "
        "the files. A branch name or time in an editor is not proof of unfinished work.\n"
        "- A merge is not a feature: say what was merged.\n"
        "- Also worked on: named documents, pages, PRs/MRs, pipelines, issues, boards and "
        "meetings from BROWSER and OTHER WINDOWS, biggest first, at most 6. Leave out the "
        "editor files and terminals already covered by Done or In progress. Put everything "
        "about one project or client on one line, whatever app it was in. Never add times up: a "
        "line that combines several things has no time.\n"
        "- Leave out personal activity everywhere, the Time line too: films, music and videos, "
        "shopping, travel, job searches, leave and HR pages, general web searches.\n"
        "- Time: active time and the 2-3 work projects or tools that took the most time. If "
        "little of the day was work, say just that.\n"
        "- Leave out a part completely (heading too) if it has nothing. At most 5 bullets per "
        "part, each under 20 words. No other headings, no intro or closing sentence.\n"
        f"{missing}"
        "- Under 180 words."
    )


def tidy_summary(text: str) -> str:
    """Even spacing: a blank line before each bold part name, none inside lists."""
    import re

    lines = [l.rstrip() for l in (text or "").strip().splitlines()]
    out: list = []
    for l in lines:
        bare = l.strip()
        if re.fullmatch(r"\*\*[^*]+\*\*:?", bare) or re.match(r"\*\*Time:?\*\*", bare):
            if out and out[-1] != "":
                out.append("")
            out.append(bare)
            continue
        if not bare:
            if out and out[-1] != "" and not (out[-1].startswith("**") and out[-1].endswith("**")):
                out.append("")
            continue
        if re.match(r"^[•*–]\s+", bare):
            bare = "- " + re.sub(r"^[•*–]\s+", "", bare)
        out.append(bare)
    text = "\n".join(out).strip()
    return re.sub(r"\n\n(?=- )", "\n", text)  # keep bullets of one part together
