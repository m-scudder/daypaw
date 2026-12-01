"""Turns a stream of samples into sessions. Pure logic: no OS calls, no clock.

Rules
- Same app, title and state as the open session, with no gap: extend it.
- Anything changed: close the open session at this sample's time, open a new one.
- Gap (more than `gap_threshold` seconds since the last sample, or the clock
  went backwards): the machine slept, shut down or DayPaw was not running.
  The open session ends at the last sample, so the gap is never counted.
- Idle (no input for `idle_threshold` seconds, or a lock-screen app is in
  front): the idle session is backdated to when input stopped, and the active
  session is trimmed back to that point. Idle sessions store no app or title.
- Sessions never cross local midnight: they are split into one row per day.
"""

from __future__ import annotations

from typing import Iterable, Optional

from . import timeutil
from .config import normalize_app
from .models import ACTIVE, IDLE, Sample, Session
from .store import Store

IDLE_THRESHOLD = 300  # 5 minutes without input
GAP_THRESHOLD = 30  # six missed 5-second ticks


class Tracker:
    def __init__(
        self,
        store: Store,
        *,
        tz=None,
        idle_threshold: int = IDLE_THRESHOLD,
        gap_threshold: int = GAP_THRESHOLD,
        lock_apps: Iterable[str] = (),
    ):
        self.store = store
        self.tz = tz
        self.idle_threshold = idle_threshold
        self.gap_threshold = gap_threshold
        self.lock_apps = {normalize_app(a) for a in lock_apps}
        self.current: Optional[Session] = None
        self.chain: list[Session] = []  # midnight-split pieces of the current session
        self.last_ts: Optional[int] = None

    # -- public -------------------------------------------------------------

    def observe(self, sample: Sample) -> None:
        t = int(sample.ts)
        with self.store.transaction():
            if self.current is not None and not self._continuous(t):
                self._close()

            state, app, title, url = self._classify(sample)
            cur = self.current

            if cur is not None and (cur.app, cur.title, cur.url, cur.state) == (app, title, url, state):
                self._extend_to(t)
            else:
                start = t
                if cur is not None:
                    if state == IDLE and cur.state == ACTIVE and sample.idle_seconds >= self.idle_threshold:
                        start = self._trim_for_idle(cur, t - int(sample.idle_seconds))
                    else:
                        self._extend_to(t)
                        self._close()
                self._open(start, t, app, title, state, url)
            self.last_ts = t

    def interrupt(self) -> None:
        """Pause, exclusion, adapter failure or shutdown: close without extending."""
        with self.store.transaction():
            if self.current is not None:
                self._close()
        self.last_ts = None

    # -- internals ----------------------------------------------------------

    def _classify(self, sample: Sample) -> tuple[str, str, str, str]:
        if sample.idle_seconds >= self.idle_threshold or normalize_app(sample.app) in self.lock_apps:
            return IDLE, "", "", ""
        return ACTIVE, sample.app, sample.title, sample.url

    def _continuous(self, t: int) -> bool:
        return self.last_ts is not None and 0 <= t - self.last_ts <= self.gap_threshold

    def _trim_for_idle(self, cur: Session, idle_start: int) -> int:
        """Shorten the active session (all its midnight pieces) to when input stopped.

        Never reaches back before this session began; returns the idle start.
        """
        idle_start = max(idle_start, self.chain[0].start)
        if idle_start > cur.end:
            self._extend_to(idle_start)
        else:
            for piece in reversed(self.chain):
                if piece.start >= idle_start:
                    self.store.delete(piece.id)
                elif piece.end > idle_start:
                    self.store.set_end(piece.id, idle_start)
                    piece.end = idle_start
        self.current = None
        self.chain = []
        return idle_start

    def _open(self, start: int, t: int, app: str, title: str, state: str, url: str = "") -> None:
        sid = self.store.open_session(start, start, app, title, state, url)
        self.current = Session(sid, start, start, app, title, state, url)
        self.chain = [self.current]
        self._extend_to(t)

    def _extend_to(self, t: int) -> None:
        cur = self.current
        while True:
            midnight = timeutil.next_local_midnight(cur.start, self.tz)
            if midnight >= t:
                break
            self.store.set_end(cur.id, midnight)
            sid = self.store.open_session(midnight, midnight, cur.app, cur.title, cur.state, cur.url)
            cur = Session(sid, midnight, midnight, cur.app, cur.title, cur.state, cur.url)
            self.current = cur
            self.chain.append(cur)
        if t > cur.end:
            self.store.set_end(cur.id, t)
            cur.end = t

    def _close(self) -> None:
        cur = self.current
        if cur is not None and cur.end <= cur.start:
            self.store.delete(cur.id)  # zero-length sessions are noise
        self.current = None
        self.chain = []
