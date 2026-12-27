"""The recording loop: every 5 seconds, read a sample and hand it to the Tracker.

Order of checks on every tick (privacy first):
1. `pause` file exists       -> close the session, record nothing.
2. config.json is invalid    -> close the session, record nothing.
3. adapter fails this tick   -> skip (a long outage becomes a gap).
4. app/title excluded        -> close the session, record nothing.
5. otherwise                 -> Tracker merges/splits/marks idle.

Log messages never contain app names or window titles.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

from . import privacy
from .adapters.base import PROBLEM_HELP, Adapter, AdapterError, problem_help
from .config import ConfigError, ConfigWatcher
from .models import ACTIVE
from .store import Store
from .timeutil import day_bounds, local_date
from .tracker import Tracker

TICK_SECONDS = 5
BREAK_SECONDS = 300  # this long without input counts as a break

PAUSED = "paused"
CONFIG_ERROR = "config-error"
ADAPTER_ERROR = "adapter-error"
EXCLUDED = "excluded"
RECORDED = "recorded"


def _stderr_log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", file=sys.stderr, flush=True)


class Recorder:
    def __init__(
        self,
        adapter: Adapter,
        store: Store,
        config: ConfigWatcher,
        pause_path: Path,
        *,
        status_path: Optional[Path] = None,
        clock: Callable[[], float] = time.time,
        tz=None,
        log: Callable[[str], None] = _stderr_log,
        code: Optional[Path] = None,
    ):
        self.adapter = adapter
        self.store = store
        self.config = config
        self.pause_path = Path(pause_path)
        self.status_path = Path(status_path) if status_path else None
        self.clock = clock
        self.tz = tz
        self._active: Optional[tuple] = None
        self.code = code  # the link to the current version, when there is one
        self._code = os.path.realpath(code) if code else None
        self._gone: Optional[float] = None
        self.log = log
        self.tracker = Tracker(store, tz=tz, lock_apps=getattr(adapter, "lock_apps", ()))
        self._reported: set[str] = set()
        self._problems: frozenset = frozenset()
        self.last_result: Optional[str] = None
        self.activities_logged = 0  # new active sessions since the recorder started
        # Start of the current stretch without a break, and the last input seen.
        self.working_since: Optional[int] = None
        self._last_input: Optional[int] = None
        # Title gaps per app since the recorder started (app names only, never titles).
        self._gaps_since: Optional[int] = None
        self._seen: dict = {}
        self._gaps: dict = {}
        self._with_project = 0  # readings whose open file belongs to a known project

    def _report_once(self, key: str, message: str) -> None:
        if key not in self._reported:
            self._reported.add(key)
            self.log(message)

    def _clear_report(self, key: str, message: Optional[str] = None) -> None:
        if key in self._reported:
            self._reported.discard(key)
            if message:
                self.log(message)

    def tick(self) -> str:
        now = int(self.clock())
        result = self._tick(now)
        self.last_result = result
        self._write_status(now, result)
        return result

    def _tick(self, now: int) -> str:
        if self._paused(now):
            self.tracker.interrupt()
            self._report_once("paused", f"Paused: '{self.pause_path.name}' file exists. Recording nothing.")
            return PAUSED
        self._clear_report("paused", "Resumed recording.")

        try:
            cfg = self.config.get()
        except ConfigError as e:
            self.tracker.interrupt()
            self._report_once("config", f"Not recording until config.json is fixed: {e}")
            return CONFIG_ERROR
        self._clear_report("config", "config.json is valid again. Recording resumed.")

        try:
            sample = self.adapter.sample(now)
        except AdapterError as e:
            self._report_once("adapter", f"Could not read the active window ({e}). Will keep trying.")
            return ADAPTER_ERROR
        self._clear_report("adapter")

        self._problems = sample.problems
        for code in sample.problems:
            self._report_once(code, problem_help(code))
        for code in list(self._reported):
            if code in PROBLEM_HELP and code not in sample.problems:
                self._clear_report(code, "Permission problem resolved.")

        self._note_input(now, sample.idle_seconds)
        if cfg.is_excluded(sample.app, sample.title, sample.url):
            self.tracker.interrupt()
            return EXCLUDED

        title, url = privacy.clean(sample.app, sample.title, sample.url)
        sample = replace(sample, title=title, url=url)
        before = self.tracker.current
        self.tracker.observe(sample)
        after = self.tracker.current
        if after is not None and after is not before and after.state == ACTIVE:
            self.activities_logged += 1
        self._count_gap(sample, now)
        return RECORDED

    def _paused(self, now: int) -> bool:
        """The pause file can hold the time when recording starts again."""
        try:
            until = self.pause_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True
        try:
            over = bool(until) and now >= float(until)
        except ValueError:
            return True
        if over:
            self.pause_path.unlink(missing_ok=True)
        return not over

    def _today(self, now: int) -> tuple:
        """(day, active seconds), looked up once a minute."""
        day = local_date(now, self.tz)
        if self._active is None or self._active[0] != day.isoformat() or now - self._active[2] >= 60:
            self._active = (day.isoformat(), self.store.active_seconds(*day_bounds(day, self.tz)), now)
        return self._active[:2]

    def _note_input(self, now: int, idle_seconds: float) -> None:
        """Only times are kept, so excluded apps count as work without being recorded."""
        last = now - int(idle_seconds)
        if self._last_input is None or last - self._last_input >= BREAK_SECONDS:
            self.working_since = last
        self._last_input = last

    def _count_gap(self, sample, now: int) -> None:
        if sample.problems or sample.idle_seconds >= self.tracker.idle_threshold \
                or sample.app in getattr(self.adapter, "lock_apps", ()):
            return
        if self._gaps_since is None:
            self._gaps_since = now
        self._seen[sample.app] = self._seen.get(sample.app, 0) + 1
        self._with_project += sample.url.startswith("project:")
        if not sample.title:
            reasons = self._gaps.setdefault(sample.app, {})
            why = sample.title_gap or "unknown"
            reasons[why] = reasons.get(why, 0) + 1

    def title_gaps(self, top: int = 6) -> list:
        """[{app, missing_pct, samples, reason}] for apps whose titles come back empty."""
        out = []
        for app, reasons in self._gaps.items():
            missing = sum(reasons.values())
            seen = self._seen.get(app, missing)
            out.append({"app": app, "missing": missing, "samples": seen,
                        "missing_pct": round(100 * missing / seen) if seen else 0,
                        "reason": max(reasons.items(), key=lambda kv: kv[1])[0]})
        return sorted(out, key=lambda g: -g["missing"])[:top]

    def _write_status(self, now: int, result: str) -> None:
        if not self.status_path:
            return
        day, active = self._today(now)
        status = {
            "active_day": day,
            "active_today": active,
            "pid": os.getpid(),
            "last_tick_utc": now,
            "last_result": result,
            "state": self.tracker.current.state if self.tracker.current else None,
            "working_since": self.working_since,
            "activities_logged": self.activities_logged,
            "problems": sorted(self._problems),
            "titles_seen": sum(self._seen.values()),
            "titles_missing": sum(sum(r.values()) for r in self._gaps.values()),
            "projects_seen": self._with_project,
            "title_gaps_since": self._gaps_since,
            "title_gaps": self.title_gaps(),
        }
        tmp = self.status_path.with_name(self.status_path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(status), encoding="utf-8")
            os.replace(tmp, self.status_path)
        except OSError:
            pass

    def outdated(self, now: float) -> str:
        """Why to stop: Homebrew put another version in place (launchd then starts it) or removed DayPaw."""
        if not self.code:
            return ""
        if os.path.exists(self.code):
            self._gone = None
            return "DayPaw was updated; starting the new version." if os.path.realpath(self.code) != self._code else ""
        if self._gone is None:
            self._gone = now
        return "DayPaw was removed; stopping." if now - self._gone >= 60 else ""  # an upgrade takes a moment

    def run(self, interval: float = TICK_SECONDS, should_stop: Callable[[], bool] = lambda: False) -> None:
        self.log("DayPaw recorder started (offline; no network access).")
        try:
            while not should_stop():
                started = time.monotonic()
                if reason := self.outdated(started):
                    self.log(reason)
                    break
                try:
                    self.tick()
                except Exception as e:  # keep recording; never log values
                    frames = traceback.extract_tb(e.__traceback__)
                    where = ", ".join(f"{Path(f.filename).name}:{f.lineno}" for f in frames[-3:])
                    self.log(f"Unexpected {type(e).__name__} at {where}; continuing.")
                    try:
                        self.tracker.interrupt()
                    except Exception:
                        pass
                elapsed = time.monotonic() - started
                time.sleep(max(0.5, interval - elapsed))
        finally:
            try:
                self.tracker.interrupt()
            except Exception:
                pass
            self.log("DayPaw recorder stopped.")
