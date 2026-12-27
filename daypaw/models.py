"""Plain data types shared by every module. All timestamps are UTC epoch seconds."""

from __future__ import annotations

from dataclasses import dataclass, field

ACTIVE = "active"
IDLE = "idle"
STATES = (ACTIVE, IDLE)


@dataclass(frozen=True)
class Sample:
    """One reading from an OS adapter."""

    ts: int  # UTC epoch seconds
    app: str
    title: str
    idle_seconds: float
    # Problem codes the adapter hit (e.g. missing permission). Never contains titles.
    problems: frozenset = field(default_factory=frozenset)
    # Browser page address without query or fragment, or "project:<folder>" for a window
    # that shows a file of a known project ("" otherwise).
    url: str = ""
    # Why the title is empty, when it is: "no-window", "no-title" ("" when it isn't empty).
    title_gap: str = ""


@dataclass
class Session:
    id: int
    start: int  # UTC epoch seconds
    end: int  # UTC epoch seconds
    app: str
    title: str
    state: str
    url: str = ""
    # Why the title is empty, when it is: "no-window", "no-title" ("" when it isn't empty).
    title_gap: str = ""

    @property
    def duration(self) -> int:
        return max(0, self.end - self.start)
