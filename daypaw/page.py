"""Notes as web pages, for people without Obsidian. Plain files on this computer:
no scripts, and a policy in each page that stops it from loading anything."""

from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path
from typing import Optional

from .obsidian import MY_NOTES, WEEKLY, previous_summary, read_existing

KEEP_DAYS, KEEP_WEEKS = 60, 12

_LINK = re.compile(r"\[\[(\d{4}-\d\d-\d\d)\]\]")
_HOURS = re.compile(r"\*\*Active minutes per hour:\*\* (.+)")
_ESCAPED = 0xE000  # private-use characters stand in for \* and friends while a line is read


def inline(text: str, links: frozenset = frozenset()) -> str:
    text = re.sub(r"\\([!-/:-@\[-`{-~])", lambda m: chr(_ESCAPED + ord(m.group(1))), text)
    text = html.escape(text)

    def link(m):
        day = date.fromisoformat(m.group(1))
        shown = f"{day:%a} {day.day} {day:%b}"
        return f'<a href="{m.group(1)}.html">{shown}</a>' if m.group(1) in links else shown

    text = _LINK.sub(link, text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*]+)\*(?![\w*])", r"<em>\1</em>", text)
    return re.sub("[\ue000-\ue07f]", lambda m: html.escape(chr(ord(m.group()) - _ESCAPED)), text)


def _hours(text: str) -> str:
    """The active minutes of each hour as bars."""
    found = {int(h): int(m) for h, m in re.findall(r"(\d\d):00 (\d+)", text)}
    busy = [h for h, m in found.items() if m]
    if not busy:
        return ""
    bars = "".join(
        f'<li><i style="height:{min(100, found.get(h, 0) * 100 // 60)}%"></i>'
        f'<span class="sr">{h:02d}:00, {found.get(h, 0)} active minutes</span>'
        f'<b aria-hidden="true">{f"{h}:00" if (h - min(busy)) % 3 == 0 else ""}</b></li>'
        for h in range(min(busy), max(busy) + 1))
    return f'<figure><figcaption>Active minutes in each hour</figcaption><ol class="hours">{bars}</ol></figure>'


def body(lines: list, links: frozenset = frozenset()) -> str:
    """HTML for the Markdown that DayPaw writes. Anything else is shown as text."""
    out, depth, table, para = [], 0, False, []

    def close(to: int = 0) -> None:
        nonlocal depth, table
        if para:
            out.append(f"<p>{' '.join(para)}</p>")
            para.clear()
        while depth > to:
            out.append("</li></ul>")
            depth -= 1
        if table:
            out.append("</tbody></table></div>")
            table = False

    for line in lines:
        line = re.sub(r"^> ?", "", line.rstrip())
        item = re.match(r"^( *)- (.*)$", line)
        if not line or line.startswith("[!"):
            if depth == 0:
                close()
        elif m := re.match(r"^(#{2,6}) (.*)$", line):
            close()
            level = min(4, len(m.group(1)))
            out.append(f"<h{level}>{inline(m.group(2), links)}</h{level}>")
        elif item:
            level = min(len(item.group(1)) // 2 + 1, depth + 1)
            if depth == 0:
                close()
            else:
                close(level)
            if depth == level:
                out.append("</li><li>")
            else:
                out.append("<ul><li>")
                depth = level
            out.append(inline(item.group(2), links))
        elif line.startswith("|"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            if not table:
                close()
                table = True
                out.append('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{inline(c)}</th>" for c in cells)
                           + "</tr></thead><tbody>")
            else:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
        elif m := _HOURS.match(line):
            close()
            out.append(_hours(m.group(1)))
        else:
            if depth or table:
                close()
            para.append(inline(line, links))
    close()
    return "\n".join(out)


STYLE = """
:root{color-scheme:light dark;--bg:#fbf6ec;--card:#fffdf8;--ink:#2b160d;--soft:#694b3b;--line:#eadfcd;--cat:#c9590c}
@media (prefers-color-scheme:dark){:root{--bg:#1b1512;--card:#251d19;--ink:#f6eadd;--soft:#c3ab9a;--line:#3b2f28;--cat:#f59a4a}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;overflow-wrap:anywhere}
main{max-width:46rem;margin:0 auto;padding:2.5rem 1.25rem 4rem}
nav{display:flex;flex-wrap:wrap;gap:.25rem 1.25rem;font-size:.9rem}nav a:last-child{margin-left:auto}
a{color:var(--cat);text-underline-offset:.2em}
h1{font-size:1.9rem;line-height:1.2;letter-spacing:-.01em;margin:1.5rem 0 .25rem}
h2{font-size:1.15rem;margin:0 0 .75rem}h3{font-size:1rem;margin:1.5rem 0 .5rem}h4{font-size:1rem;margin:1rem 0 .5rem}
p{margin:.75rem 0}.lead{color:var(--soft);margin:0 0 1.75rem}
section,details{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1.25rem 1.5rem;margin:0 0 1rem}
section>:last-child,details>:last-child{margin-bottom:0}
summary{cursor:pointer;font-weight:600}details[open] summary{margin-bottom:.75rem}
ul{margin:.25rem 0 1rem;padding-left:1.2rem}li{margin:.3rem 0}li ul{margin:.25rem 0}
em{color:var(--soft);font-style:normal;font-size:.9rem}
code{font-size:.85em;color:var(--soft)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{text-align:left;vertical-align:top;padding:.4rem .75rem .4rem 0;border-bottom:1px solid var(--line)}td:first-child{white-space:nowrap;font-variant-numeric:tabular-nums}
figure{margin:0 0 1.75rem}figcaption{color:var(--soft);font-size:.9rem;margin-bottom:.5rem}
.hours{display:flex;gap:3px;height:6.5rem;list-style:none;margin:0;padding:0 0 1.4rem}
.hours li{flex:1;max-width:3rem;margin:0;position:relative;display:flex;align-items:flex-end;border-bottom:1px solid var(--line)}
.hours i{display:block;width:100%;background:var(--cat);border-radius:3px 3px 0 0}
.hours b{position:absolute;top:100%;left:0;font-weight:400;font-size:.8rem;color:var(--soft)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
"""


def page(text: str, links: frozenset = frozenset(), nav: str = "", fallback: str = "") -> str:
    """One note as a page. `fallback` is a summary for a note that has none yet."""
    front, _, rest = text.partition("\n---\n")
    if fallback and previous_summary(text) is None:
        rest = re.sub(r"(\n## Summary\n\n).*?(?=\n## |\Z)", lambda m: m.group(1) + fallback + "\n", rest, count=1, flags=re.S)
    rest, _, mine = rest.partition("\n" + MY_NOTES + "\n")
    head, *parts = re.split(r"^## (.+)$", rest, flags=re.M)
    title = next((l[2:] for l in head.splitlines() if l.startswith("# ")), "DayPaw")
    lead = body([l for l in head.splitlines() if not l.startswith("# ")], links)
    out, hours = [], ""
    for name, content in zip(parts[::2], parts[1::2]):
        lines = content.strip("\n").splitlines()
        if name in ("Work log", "Details"):
            chart = next((l for l in lines if _HOURS.search(l)), "")
            hours = hours or _hours(chart)
            shown = {"Work log": "Everything you worked on", "Details": "Timeline and all windows"}[name]
            out.append(f"<details><summary>{shown}</summary>{body([l for l in lines if l != chart], links)}</details>")
        else:
            out.append(f"<section><h2>{inline(name)}</h2>{body(lines, links)}</section>")
    if mine.strip():
        out.append(f"<section><h2>My notes</h2>{body(mine.strip().splitlines(), links)}</section>")
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)} · DayPaw</title><style>{STYLE}</style></head><body><main>"
            + (f"<nav aria-label=\"Other days\">{nav}</nav>" if nav else "")
            + f"<h1>{inline(title)}</h1><div class=\"lead\">{lead}</div>{hours}" + "\n".join(out)
            + "</main></body></html>\n")


def _week_of(day: str) -> str:
    y, w, _ = date.fromisoformat(day).isocalendar()
    return f"{y}-W{w:02d}"


def _label(name: str) -> str:
    if "W" in name:
        return f"Week {int(name[-2:])}"
    day = date.fromisoformat(name)
    return f"{day:%a} {day.day} {day:%b}"


def write_pages(notes: Path, out: Path, fallback: Optional[dict] = None) -> list:
    """A page for every recent note. Returns the names written, days first, oldest first."""
    days = sorted(notes.glob("????-??-??.md"))[-KEEP_DAYS:]
    weeks = sorted((notes / WEEKLY).glob("????-W??.md"))[-KEEP_WEEKS:]
    found = {p.stem: p for p in days + weeks if read_existing(p)[0] is not None}
    links = frozenset(found)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in out.glob("*.html"):
        old.unlink()
    for name, path in found.items():
        same = [n for n in found if ("W" in n) == ("W" in name)]
        i = same.index(name)
        nav = [f'<a href="{n}.html">{arrow}</a>' for n, arrow in
               ((same[i - 1] if i else "", f"← {_label(same[i - 1])}"),
                (same[i + 1] if i + 1 < len(same) else "", f"{_label(same[i + 1])} →" if i + 1 < len(same) else ""))
               if n]
        if "W" not in name and _week_of(name) in found:
            nav.append(f'<a href="{_week_of(name)}.html">{_label(_week_of(name))}</a>')
        target = out / f"{name}.html"
        target.write_text(page(path.read_text(encoding="utf-8"), links, "".join(nav), (fallback or {}).get(name, "")),
                          encoding="utf-8")
        target.chmod(0o600)
    return list(found)
