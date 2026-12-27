"""The weekly recap: one note per week, Monday to Sunday.

Built like the daily summary: DayPaw works out projects, groups and times from
the recorded windows and local git, and the model only rewords commit messages.
A busy project gets several short sentences, a few commits each, so every
sentence can be checked against its own commits.

`<vault>/<folder>/Weekly/2026-W52.md` is written once the week is over, or with
`daypaw week` at any time. Text under "## My notes" is kept.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

from . import gitwork, summary as summaries
from .obsidian import (FINAL, IN_PROGRESS, MY_NOTES, NEEDS_SUMMARY, RETRY_DAYS, STATUS_KEY, WEEKLY,
                       Summarizer, _clock, _yaml_str, check_vault, notes_dir, read_existing, write_atomic, write_summary)
from .report import DayReport, build_day_report, title_coverage
from .summary import Also, Plan, Project, _facts, _join, _md, _sentence, _unfinished
from .timeutil import format_duration, local_date

WEEKS_BACK = 2         # finished weeks the scheduled run fills in
MAX_PROJECTS = 8
MAX_ALSO = 8
PER_SENTENCE = 5       # commits reworded together
MAX_SENTENCES = 4      # per project
MIN_ALSO = 15 * 60     # seconds in a week before something is worth a line
MIN_TICKETS = 5 * 60   # ... for tickets: opened briefly, but they name the work


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_name(first: date) -> str:
    year, week, _ = first.isocalendar()
    return f"{year}-W{week:02d}"


def week_label(first: date) -> str:
    last = first + timedelta(days=6)
    start = f"{first.day}" if first.month == last.month else f"{first.day} {first:%B}"
    if first.year != last.year:
        start += f" {first.year}"
    return f"{start}–{last.day} {last:%B %Y}"


@dataclass
class WeekPlan(Plan):
    days: list = field(default_factory=list)  # [(date, active seconds, [names of what took the most time])]
    WHAT = "group of commits"

    def _asks(self) -> list:
        shown = list(dict.fromkeys(p.name for p in self.done))[:MAX_PROJECTS]
        return [p for p in self.done if p.name in shown and p.worth_rewording()]

    def render(self, words: Optional[dict] = None) -> str:
        words = words or {}
        out: list = []
        projects: dict = {}
        for p in self.done:
            projects.setdefault(p.name, []).append(p)
        if projects:
            out.append("**Finished**")
            for parts in list(projects.values())[:MAX_PROJECTS]:
                if len(parts) == 1:
                    out.append(self._line(parts[0], words.get(id(parts[0])), True))
                    continue
                out.append(f"- **{_md(parts[0].name)}** ({format_duration(parts[0].seconds)})"
                           if parts[0].seconds >= summaries.MIN_ITEM else f"- **{_md(parts[0].name)}**")
                out += [f"  - {_md(words.get(id(p)) or p.plain)}" for p in parts]
                if parts[-1].more:
                    out.append(f"  - {_more(parts[-1].more)}")
            if len(projects) > MAX_PROJECTS:
                out.append(f"- Also: {_md(', '.join(list(projects)[MAX_PROJECTS:]))}")
            out.append("")
        if self.progress:
            out.append("**Still open**")
            out += [self._line(p, None, p.name not in projects) for p in self.progress[:MAX_PROJECTS]]
            out.append("")
        if self.also:
            out += ["**Also worked on**"] + [f"- {a.text()}" for a in self.also] + [""]
        out.append(f"**Time:** {self.time_line()}")
        return "\n".join(out)

    def time_line(self) -> str:
        text = super().time_line()
        worked = [d for d in self.days if d[1] >= 600]
        if len(worked) > 1:
            text = text.replace(" active", f" active over {len(worked)} days", 1)
        return text


def _more(n: int) -> str:
    return f"{n} more commit{'' if n == 1 else 's'}"


def week_reports(store, config, first: date, tz=None) -> list:
    return [build_day_report(store, config, first + timedelta(days=i), tz) for i in range(7)]


def build_week(reports: list, coding: list, include_titles: bool = True, tz=None) -> WeekPlan:
    whole = DayReport(day=reports[0].day, active_seconds=sum(r.active_seconds for r in reports),
                      titled_seconds=sum(r.titled_seconds for r in reports),
                      segments=[s for r in reports for s in r.segments])
    spent, items = summaries.sort_time(whole, coding, include_titles)
    plan = WeekPlan(whole.active_seconds, few_titles=include_titles and title_coverage(whole) < 20)
    also = []
    for d in sorted(coding, key=lambda d: (-spent[id(d)], -len(d.commits), d.name.casefold())):
        secs = spent[id(d)]
        messages, plain = _facts(d.commits)
        groups = _split(messages)
        left = len(messages) - sum(len(g) for g in groups)
        for g in groups:
            plan.done.append(Project(d.name, secs, g, _sentence(g), more=left if g is groups[-1] else 0))
        if plain:
            plan.done.append(Project(d.name, secs, plain=plain))
        if d.uncommitted:
            plan.progress.append(Project(d.name, secs, plain=_unfinished(d)))
        if not (messages or plain or d.uncommitted):
            also.append(Also(d.name, secs))
    also += summaries.group(list(items.values()))
    plan.also = summaries.ranked([a for a in also if a.seconds >= (MIN_TICKETS if a.name == "Tickets" else MIN_ALSO)], MAX_ALSO)
    plan.days = [(r.day, r.active_seconds, _main_things(r, coding, include_titles, tz))
                 for r in reports if r.active_seconds]
    return plan


def _split(messages: list) -> list:
    """Even groups of a few messages, in the order the work was done."""
    kept = messages[:PER_SENTENCE * MAX_SENTENCES]
    if not kept:
        return []
    n = -(-len(kept) // PER_SENTENCE)
    size, extra = divmod(len(kept), n)
    out, at = [], 0
    for i in range(n):
        end = at + size + (i < extra)
        out.append(kept[at:end])
        at = end
    return out


def _main_things(r: DayReport, coding: list, include_titles: bool, tz) -> list:
    today = [replace(d, commits=[c for c in d.commits if local_date(c.ts, tz) == r.day], uncommitted=[],
                     uncommitted_total=0) for d in coding]
    plan = summaries.build_plan(r, today, include_titles)
    things = [(p.name, p.seconds) for p in plan.done] + [(a.name, a.seconds) for a in plan.also if a.name != summaries.UNNAMED]
    return [name for name, secs in sorted(things, key=lambda x: -x[1])[:3]]


def plan_week(store, config, first: date, *, tz=None, include_titles: bool = True,
              git_cache: Optional[Path] = None, git_runner=None, repos: Optional[list] = None) -> Optional[WeekPlan]:
    """The week's facts, or None when nothing was recorded."""
    reports = week_reports(store, config, first, tz)
    if not any(r.active_seconds for r in reports):
        return None
    whole = DayReport(day=first, segments=[s for r in reports for s in r.segments])
    coding = gitwork.for_report(whole, config, tz, days=7, cache_path=git_cache, with_uncommitted=True,
                                run=git_runner, repos=repos)
    return build_week(reports, coding, include_titles, tz)


def render_note(first: date, plan: WeekPlan, *, status: str, model: str, summary: str, my_notes: str = "",
                at: Optional[str] = None, retry: bool = False) -> str:
    out = ["---", f"week: {week_name(first)}", f"from: {first.isoformat()}",
           f"to: {(first + timedelta(days=6)).isoformat()}", f"active_minutes: {plan.active_seconds // 60}",
           f"active_days: {len(plan.days)}",
           "projects: [" + ", ".join(_yaml_str(n) for n in dict.fromkeys(p.name for p in plan.done + plan.progress)) + "]",
           f"summary_model: {_yaml_str(model)}", f"{STATUS_KEY}: {status}", "tags: [daypaw, daypaw-week]", "---", "",
           f"# Week {first.isocalendar()[1]}, {week_label(first)}", "", "## Summary", "", summary, ""]
    when = f" at {at}, before the week ended. The final recap comes after Sunday" if at else ""
    again = " The wording is tidied up once the local model can be reached." if retry else ""
    out += [f"*Written by {model} on this Mac{when}.{again}*", "", "## Day by day", ""]
    for day, seconds, things in plan.days:
        what = f": {_md(_join(things))}" if things else ""
        out.append(f"- [[{day.isoformat()}]] {day:%A}, {format_duration(seconds)}{what}")
    return "\n".join(out + ["", MY_NOTES, "", my_notes.strip("\n")]).rstrip() + "\n"


def week_path(settings: dict, first: date) -> Path:
    return notes_dir(settings) / WEEKLY / f"{week_name(first)}.md"


def export_week(store, config, first: date, today: date, *, tz=None, summarizer: Optional[Summarizer] = None,
                force: bool = False, home: Optional[Path] = None, log: Callable[[str], None] = lambda m: None,
                plan: Optional[WeekPlan] = None, written: Optional[tuple] = None, **git) -> Optional[str]:
    """Write one week's note. Returns the status written, or None if skipped."""
    settings = config.obsidian
    check_vault(settings, home)
    path = week_path(settings, first)
    status, my_notes, ours, _ = read_existing(path)
    if not ours:
        log(f"Skipped {path.name}: a note with that name exists and was not written by DayPaw.")
        return None
    if status == FINAL and not force:
        return None
    if plan is None:
        plan = plan_week(store, config, first, tz=tz, **git,
                         include_titles=bool(config.summary.get("include_titles", True)))
    if plan is None:
        return None
    model, summary, error = (*written, None) if written else write_summary(plan, summarizer)
    days_since = (today - (first + timedelta(days=7))).days
    new_status, at = FINAL, None
    if days_since < 0:
        new_status, at = IN_PROGRESS, _clock(int(time.time()), tz)
    elif error is not None and days_since < RETRY_DAYS:
        new_status = NEEDS_SUMMARY
        log(f"Plain recap for {path.stem} ({type(error).__name__}); will retry.")
    write_atomic(path, render_note(first, plan, status=new_status, model=model, summary=summary,
                                   my_notes=my_notes, at=at, retry=new_status == NEEDS_SUMMARY))
    log(f"Wrote {path} ({new_status}).")
    return new_status


def export_weeks(store, config, today: date, *, summarizer: Optional[Summarizer] = None, **kw) -> dict:
    """The scheduled run: the weeks that are over and have no final note yet."""
    if not config.obsidian.get("summarize", True):
        summarizer = None
    this = monday(today)
    weeks = [this - timedelta(days=7 * i) for i in range(WEEKS_BACK, 0, -1)]
    return {w: export_week(store, config, w, today, summarizer=summarizer, **kw) for w in weeks}
