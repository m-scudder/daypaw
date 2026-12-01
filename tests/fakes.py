"""Synthetic helpers. No test touches the real OS, clock, network or data."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from daypaw.models import Sample
from daypaw.store import Store
from daypaw.tracker import Tracker

UTC = timezone.utc
NEW_YORK = ZoneInfo("America/New_York")
KOLKATA = ZoneInfo("Asia/Kolkata")


def ts(year, month, day, hour=0, minute=0, second=0, tz=UTC) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=tz).timestamp())


def sample(t: int, app="Editor", title="notes.txt", idle=0.0, problems=(), url="") -> Sample:
    return Sample(ts=t, app=app, title=title, idle_seconds=idle, problems=frozenset(problems), url=url)


def feed(tracker: Tracker, start: int, seconds: int, step: int = 5, **kw) -> int:
    """Feed one sample every `step` seconds over [start, start+seconds]. Returns last ts."""
    t = start
    while t <= start + seconds:
        tracker.observe(sample(t, **kw))
        t += step
    return t - step


def rows(store: Store):
    return [(s.start, s.end, s.app, s.title, s.state) for s in store.all_sessions()]


def new_tracker(tz=UTC, **kw):
    store = Store(":memory:")
    return store, Tracker(store, tz=tz, **kw)


class FakeClock:
    def __init__(self, t: int):
        self.t = t

    def __call__(self) -> float:
        return float(self.t)

    def advance(self, seconds: int) -> None:
        self.t += seconds


class ScriptedAdapter:
    """Returns queued (app, title, idle) readings; raises an exception if one is queued."""

    lock_apps = frozenset({"loginwindow"})

    def __init__(self, readings: Optional[Iterable] = None, problems=()):
        self.readings = list(readings or [])
        self.default = ("Editor", "notes.txt", 0.0)
        self.problems = frozenset(problems)

    def sample(self, t: int) -> Sample:
        item = self.readings.pop(0) if self.readings else self.default
        if isinstance(item, Exception):
            raise item
        app, title, idle = item
        return Sample(ts=t, app=app, title=title, idle_seconds=idle, problems=self.problems)
