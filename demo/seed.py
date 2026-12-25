"""Fills an empty DayPaw data folder with one made-up day: someone building a small bakery website.
Every name, page and commit here is invented. Usage: python3 demo/seed.py <data folder> <work folder>"""
import json, os, subprocess, sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daypaw.store import Store

data, work = Path(sys.argv[1]), Path(sys.argv[2])
data.mkdir(parents=True, exist_ok=True)
day = date.today() - timedelta(days=1)
at = lambda clock: datetime(day.year, day.month, day.day, *map(int, clock.split(":")))
repo = work / "crumb-bakery-site"
CHROME, CODE = "Google Chrome", "Code"
plan = [
    ("09:05", 34, "Notes", "Bakery site: what is left", ""),
    ("09:39", 26, CHROME, "Crumb Bakery homepage - Figma", "https://www.figma.com/design/demo"),
    ("10:05", 92, CODE, "menu.html — crumb-bakery-site", ""),
    ("11:37", 18, CHROME, "Order cut-off times - Google Docs", "https://docs.google.com/document/d/demo/edit"),
    ("12:50", 85, CODE, "orders.js — crumb-bakery-site", ""),
    ("14:15", 22, CHROME, "How to round prices in JavaScript - Stack Overflow", "https://stackoverflow.com/questions/1/demo"),
    ("14:37", 64, CODE, "orders.js — crumb-bakery-site", ""),
    ("15:41", 25, "Zoom", "Call with Crumb Bakery", ""),
    ("16:06", 38, CHROME, "Launch checklist - Google Sheets", "https://docs.google.com/spreadsheets/d/demo/edit"),
    ("16:44", 41, CODE, "opening-hours.html — crumb-bakery-site", ""),
]
store = Store(data / "daypaw.db")
with store.transaction():
    for clock, minutes, app, title, url in plan:
        a = int(at(clock).timestamp())
        store.open_session(a, a + minutes * 60, app, title, "active", url)
store.close()

repo.mkdir(parents=True)
def git(*args, when=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="Sample", GIT_AUTHOR_EMAIL="sample@example.com", GIT_COMMITTER_NAME="Sample", GIT_COMMITTER_EMAIL="sample@example.com")
    if when: env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL)
git("init", "-b", "main"); git("config", "user.email", "sample@example.com"); git("config", "user.name", "Sample")
for clock, file, lines, subject in [
    ("11:30", "pages/menu.html", 84, "Add the menu page with today's bakes"),
    ("14:10", "orders/orders.js", 61, "Take cake orders until 6 pm the day before"),
    ("15:36", "orders/orders.js", 47, "Round order totals to the nearest rupee"),
    ("17:22", "pages/opening-hours.html", 29, "Show holiday opening hours"),
]:
    p = repo / file
    p.parent.mkdir(exist_ok=True)
    p.write_text((p.read_text() if p.exists() else "") + "".join(f"line {i} {subject}\n" for i in range(lines)))
    git("add", "."); git("commit", "-m", subject, when=at(clock).astimezone().isoformat())
(data / "config.json").write_text(json.dumps({
    "obsidian": {"vault": str(work / "vault"), "folder": "Daily"},
    "git": {"roots": [str(work)]},
    "summary": {"model": "auto", "include_titles": True}}, indent=1))
print(day.isoformat())
