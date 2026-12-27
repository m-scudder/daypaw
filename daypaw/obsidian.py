"""Daily notes in an Obsidian vault: one Markdown file per day.

`export_days` writes `<vault>/<folder>/YYYY-MM-DD.md`:
- today's note is refreshed with the data so far (no model call, marked in-progress);
- each finished day gets a final note with the local-model summary;
- if the model can't be reached (Ollama not running), the note gets the plain
  summary, is marked needs-summary, and the next runs try again for a few days.

Anything you write under "## My notes" is kept when DayPaw rewrites a note.
Files DayPaw did not create are never overwritten.

Because nothing may leave this machine, a vault in a synced location (iCloud
Drive, Dropbox, Google Drive, OneDrive, iCloud Desktop & Documents) or with a
sync plugin turned on is refused unless config.json says
"allow_synced_vault": true.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

from .llm import EmptyAnswer
from . import web
from .report import (DayReport, areas, big_snapshot, build_day_report, short_files, tidy_summary,
                     title_coverage)
from . import gitwork, summary as summaries
from .timeutil import format_duration

FINAL = "final"
IN_PROGRESS = "in-progress"
NEEDS_SUMMARY = "needs-summary"
MY_NOTES = "## My notes"
WEEKLY = "Weekly"  # the folder for weekly notes, inside the notes folder
STATUS_KEY = "daypaw_status"

SYNC_PLUGINS = ("obsidian-git", "remotely-save", "remotely-secure", "obsidian-livesync",
                "syncthing", "self-hosted-livesync", "fit", "obsidian-dropbox")
SYNC_FOLDER_WORDS = ("dropbox", "google drive", "googledrive", "onedrive", "icloud",
                     "mobile documents", "cloudstorage", "box sync", "pcloud", "mega")


class VaultError(Exception):
    pass


# -- where the vault is, and whether it is safe -------------------------------

def vault_dir(settings: dict) -> Path:
    return Path(os.path.expanduser(str(settings.get("vault") or "~/DayPaw Vault")))


def notes_dir(settings: dict) -> Path:
    folder = str(settings.get("folder") or "").strip().strip("/\\")
    return vault_dir(settings) / folder if folder else vault_dir(settings)


def sync_problem(vault: Path, home: Optional[Path] = None) -> Optional[str]:
    """Why this vault would leave the machine, or None if it stays local."""
    home = Path(home or Path.home())
    real = Path(os.path.realpath(vault))
    text = str(real).casefold()
    for word in SYNC_FOLDER_WORDS:
        if word in text:
            return f"{real} is inside a cloud-synced folder ({word})"
    clouddocs = home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    for name in ("Documents", "Desktop"):
        try:
            inside = real.is_relative_to(Path(os.path.realpath(home / name)))
        except ValueError:
            inside = False
        if inside and (clouddocs / name).exists():
            return f"{real} is in ~/{name}, which iCloud Desktop & Documents syncs"
    obs = real / ".obsidian"
    try:
        core = json.loads((obs / "core-plugins.json").read_text(encoding="utf-8"))
        enabled = core if isinstance(core, list) else [k for k, v in core.items() if v]
        if "sync" in enabled:
            return "Obsidian Sync is turned on for this vault"
    except (OSError, ValueError, AttributeError):
        pass
    try:
        community = json.loads((obs / "community-plugins.json").read_text(encoding="utf-8"))
        for plugin in community if isinstance(community, list) else []:
            if any(s in str(plugin).casefold() for s in SYNC_PLUGINS):
                return f"the sync plugin '{plugin}' is enabled in this vault"
    except (OSError, ValueError):
        pass
    return None


def check_vault(settings: dict, home: Optional[Path] = None) -> Path:
    vault = vault_dir(settings)
    if settings.get("allow_synced_vault") is True:
        return vault  # the owner chose a synced vault knowingly
    problem = sync_problem(vault, home)
    if problem:
        raise VaultError(f"Not writing the notes: {problem}, so your activity would "
                         "leave this Mac. Set \"obsidian\": {\"vault\": ...} in config.json to a "
                         "local folder, or add \"allow_synced_vault\": true to accept that.")
    return vault


# -- Markdown ----------------------------------------------------------------

MAX_TITLE = 200
_MD_SPECIAL = re.compile(r"([\\`*_\[\]#<>|~=$^])")


def md(text: str) -> str:
    """Window titles as plain text: no accidental links, tags, tables or HTML. A page
    can use its whole text as its title, so very long ones are cut."""
    text = " ".join((text or "").split())
    return _MD_SPECIAL.sub(r"\\\1", text if len(text) <= MAX_TITLE else text[:MAX_TITLE - 1].rstrip() + "…")


def _clock(ts, tz) -> str:
    from .timeutil import to_local

    return to_local(ts, tz).strftime("%H:%M") if ts is not None else "--:--"


def _yaml_str(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _home(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def render_work_log(r: DayReport, coding, tz, include_titles: bool) -> list:
    out = ["## Work log", ""]
    if coding:
        out += ["### Code", ""]
        for d in coding:
            meta = [f"`{_home(d.path)}`"]
            if d.seconds:
                meta.append(f"{format_duration(d.seconds)}")
            if d.branches:
                meta.append("branch " + " → ".join(md(b) for b in d.branches[-3:]))
            if d.events:
                meta.append(", ".join(f"{n} {k}" for k, n in sorted(d.events.items())))
            out.append(f"**{md(d.name)}** · " + " · ".join(meta))
            for c in d.commits:
                if big_snapshot(c):
                    what = f"bulk import, {len(c.files)} files"
                else:
                    what = f"+{c.added} −{c.deleted} · {', '.join(md(x) for x in areas([f[0] for f in c.files]))}"
                branch = f" · {md(c.branch)}" if c.branch else ""
                out.append(f"- ✔ {_clock(c.ts, tz)} {md(c.subject)} ({what}{branch})")
            if d.uncommitted:
                files = [(u[1], u[2], u[3]) for u in d.uncommitted]
                add = sum(f[1] for f in files)
                rem = sum(f[2] for f in files)
                out.append(f"- ✎ Not committed yet: +{add} −{rem} in {len(files)} "
                           f"file{'s' if len(files) != 1 else ''} — {md(short_files(files, 5))}")
            out.append("")
    web_rows = [(svc, secs, items) for svc, secs, items in r.web if secs >= 30]
    if web_rows:
        out += ["### Docs, tools and pages", ""]
        for service, secs, items in web_rows:
            shown = [(i, t) for i, t in items if t >= 30][:6] if include_titles else []
            what = ", ".join(f"{md(i)} ({format_duration(t)})" for i, t in shown)
            extra = len([1 for _, t in items if t >= 30]) - len(shown)
            if extra > 0:
                what += f", +{extra} more"
            out.append(f"- **{md(service)}** {format_duration(secs)}" + (f" — {what}" if what else ""))
        out.append("")
    other = [(a, t, s_) for a, t, s_ in r.by_title if t and s_ >= 60 and not web.is_browser(a)]
    if include_titles and other:
        out += ["### Other windows", ""]
        out += [f"- {md(a)} — {md(t)} ({format_duration(s_)})" for a, t, s_ in other[:12]]
        out.append("")
    out.append("**Apps:** " + " · ".join(f"{md(a)} {format_duration(t)}" for a, t in r.by_app if t >= 60))
    out.append("")
    return out


def _callout(lines: list) -> list:
    return [("> " + l) if l else ">" for l in lines]


def render_details(r: DayReport, tz, include_titles: bool) -> list:
    inner = ["[!info]- Timeline, all windows and hours", ""]
    if r.timeline:
        inner += ["**Timeline**", "", "| Time | App | Window |", "|---|---|---|"]
        for a, b, app, title in r.timeline:
            what = md(title) if include_titles and title else ""
            inner.append(f"| {_clock(a, tz)}–{_clock(b, tz)} | {md(app)} | {what} |")
        inner.append("")
    titled = [x for x in r.by_title if x[1]]
    if include_titles and titled:
        inner += ["**All windows**", ""]
        inner += [f"- {md(a)} — {md(t)}: {format_duration(s_)}" for a, t, s_ in titled[:80]]
        inner.append("")
    if r.hourly:
        inner.append("**Active minutes per hour:** " + ", ".join(
            f"{h:02d}:00 {secs // 60}" for h, secs in r.hourly.items()))
    return ["## Details", ""] + _callout(inner) + [""]


def render_note(r: DayReport, tz=None, *, status: str, summary: Optional[str] = None,
                model: Optional[str] = None, summary_note: Optional[str] = None,
                include_titles: bool = True, my_notes: str = "", coding=None,
                summary_at: Optional[str] = None) -> str:
    coding = coding or []
    front = [
        "---",
        f"date: {r.day.isoformat()}",
        f"weekday: {r.day.strftime('%A')}",
        f"active_minutes: {r.active_seconds // 60}",
        f"idle_minutes: {r.idle_seconds // 60}",
        f"first_activity: {_yaml_str(_clock(r.first_active, tz))}",
        f"last_activity: {_yaml_str(_clock(r.last_active, tz))}",
        f"commits: {sum(len(d.commits) for d in coding)}",
        "repos: [" + ", ".join(_yaml_str(d.name) for d in coding) + "]",
        "top_apps: [" + ", ".join(_yaml_str(a) for a, _ in r.by_app[:3]) + "]",
        "web_services: [" + ", ".join(_yaml_str(s_) for s_, t, _ in r.web[:8] if t >= 60) + "]",
        f"title_coverage: {title_coverage(r)}",
        f"app_switches: {r.switches}",
    ]
    if model:
        front.append(f"summary_model: {_yaml_str(model)}")
    front += [f"{STATUS_KEY}: {status}", "tags: [daypaw]", "---", ""]

    out = front + [f"# {r.day.strftime('%A %d %B %Y')}", ""]
    out.append(f"**Active** {format_duration(r.active_seconds)} · **Idle** "
               f"{format_duration(r.idle_seconds)} · {_clock(r.first_active, tz)}–"
               f"{_clock(r.last_active, tz)}")
    if include_titles and title_coverage(r) < 50:
        out.append(f"*Window titles were recorded for only {title_coverage(r)}% of this day, so "
                   "details are thin.*")
    out.append("")

    out.append("## Summary")
    out.append("")
    if summary:
        when = (f" at {summary_at}, before the day ended. The final summary comes after midnight"
                if summary_at and status == IN_PROGRESS else "")
        body = re.sub(r"^#{1,3}\s+", "#### ", tidy_summary(summary), flags=re.M)  # keep the note's own sections intact
        retry = " The wording is tidied up once the local model can be reached." if summary_note else ""
        out += [body, "", f"*Written by {model} on this Mac{when}.{retry}*"]
    elif status == IN_PROGRESS:
        out.append("*The day isn't over yet. The summary is written after midnight, or now with "
                   "`daypaw summarize`.*")
    else:
        out.append(f"*No summary yet{': ' + summary_note if summary_note else ''}. "
                   "DayPaw tries again on its next run.*")
    out.append("")

    out += render_work_log(r, coding, tz, include_titles)
    out += render_details(r, tz, include_titles)
    out += [MY_NOTES, "", my_notes.strip("\n")]
    return "\n".join(out).rstrip() + "\n"


_WRITTEN_BY = re.compile(r"^\*Written by (.+?) on this Mac(?: at (\d\d:\d\d))?[^*]*\*$", re.M)


def previous_summary(text: str) -> Optional[tuple]:
    """(summary, model, time) from a note DayPaw wrote, or None."""
    m = re.search(r"\n## Summary\n\n(.*?)(?=\n## |\Z)", text, re.S)
    if not m:
        return None
    body = m.group(1).rstrip()
    w = None
    for w in _WRITTEN_BY.finditer(body):
        pass
    if w is None:
        return None
    summary = body[:w.start()].strip()
    return (summary, w.group(1), w.group(2)) if summary else None


def read_existing(path: Path) -> tuple[Optional[str], str, bool, Optional[tuple]]:
    """(status, my_notes, ours, previous summary). `ours` is False for a file DayPaw did not write."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "", True, None
    m = re.search(rf"^{STATUS_KEY}: (\S+)$", text.split("\n---", 1)[0], re.M)
    if not text.startswith("---") or not m:
        return None, "", False, None
    notes = text.split("\n" + MY_NOTES + "\n", 1)
    return m.group(1), (notes[1] if len(notes) == 2 else ""), True, previous_summary(text)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# -- exporting ---------------------------------------------------------------

Summarizer = Callable[[str, str], tuple]  # (prompt, system) -> (model, reply)
RETRY_DAYS = 3  # how long a finished day waits for the model before its plain summary is final


def write_summary(plan, summarizer: Optional[Summarizer]) -> tuple:
    """(model, text, error). The text is complete even when the model fails."""
    prompt = plan.prompt()
    if not prompt or summarizer is None:
        return summaries.PLAIN, plan.render(), None
    problem: Exception = EmptyAnswer("The local model's answer couldn't be used.")
    for _ in range(2):  # a model sometimes thinks until it runs out of room; the next try is usually fine
        try:
            model, reply = summarizer(prompt, summaries.SYSTEM)
        except EmptyAnswer as e:
            problem = e
            continue
        except Exception as e:  # LLMError, connection refused, timeout...
            return summaries.PLAIN, plan.render(), e
        words = plan.check(reply)
        if words:
            return model, plan.render(words), None
    return summaries.PLAIN, plan.render(), problem


def export_day(store, config, day: date, *, tz=None, summarizer: Optional[Summarizer],
               in_progress: bool, force: bool = False, home: Optional[Path] = None,
               log: Callable[[str], None] = lambda m: None, git_cache: Optional[Path] = None,
               git_runner=None, repos: Optional[list] = None, written: Optional[tuple] = None,
               last_try: bool = False, coding: Optional[list] = None) -> Optional[str]:
    """Write one day's note. Returns the status written, or None if skipped.

    `written` is a (model, summary) made already, `coding` the day's git work if known. With `last_try`, a day whose
    model can't be reached is finished with the plain summary."""
    settings = config.obsidian
    check_vault(settings, home)
    path = notes_dir(settings) / f"{day.isoformat()}.md"
    status, my_notes, ours, previous = read_existing(path)
    if not ours:
        log(f"Skipped {path.name}: a note with that name exists and was not written by DayPaw.")
        return None
    if status == FINAL and not force:
        return None
    r = build_day_report(store, config, day, tz)
    if not r.active_seconds:
        return None
    include_titles = bool(config.summary.get("include_titles", True))
    if coding is None:
        coding = gitwork.for_report(r, config, tz, cache_path=git_cache, with_uncommitted=in_progress,
                                    run=git_runner, repos=repos)
    summary = model = note = at = None
    new_status = IN_PROGRESS if in_progress else FINAL
    if written is not None or summarizer is not None or not in_progress:
        error = None
        if written is not None:
            model, summary = written
        else:
            model, summary, error = write_summary(summaries.build_plan(r, coding, include_titles), summarizer)
        if in_progress:
            at = _clock(int(time.time()), tz)
        if error is not None and not in_progress and not last_try:
            note = str(error).split("\n")[0][:200]
            new_status = NEEDS_SUMMARY
            log(f"Plain summary for {day.isoformat()} ({type(error).__name__}); will retry.")
    elif previous:
        summary, model, at = previous  # keep a summary asked for earlier today
    write_atomic(path, render_note(r, tz, status=new_status, summary=summary, model=model,
                                   summary_note=note, include_titles=include_titles,
                                   my_notes=my_notes, coding=coding, summary_at=at))
    log(f"Wrote {path} ({new_status}).")
    return new_status


def export_days(store, config, today: date, *, tz=None, summarizer: Optional[Summarizer],
                home: Optional[Path] = None, log: Callable[[str], None] = lambda m: None,
                **git) -> dict:
    """The scheduled run: finish recent past days, refresh today."""
    settings = config.obsidian
    want_summary = bool(settings.get("summarize", True))
    results = {}
    lookback = max(0, int(settings.get("lookback_days", 14)))
    for i in range(lookback, 0, -1):
        day = today - timedelta(days=i)
        results[day] = export_day(store, config, day, tz=tz,
                                  summarizer=summarizer if want_summary else None,
                                  in_progress=False, home=home, log=log, last_try=i > RETRY_DAYS, **git)
    results[today] = export_day(store, config, today, tz=tz, summarizer=None,
                                in_progress=True, home=home, log=log, **git)
    return results
