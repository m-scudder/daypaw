"""The adapter interface. Each OS adapter returns one Sample per call."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Protocol

from ..models import Sample


class AdapterError(Exception):
    """A sample could not be read this tick (the tick is skipped)."""


# Problem codes an adapter may report in Sample.problems.
NO_AUTOMATION = "macos-automation-denied"
NO_ACCESSIBILITY = "macos-accessibility-denied"
ELEVATED_WINDOW = "windows-elevated-window"
NO_BROWSER_AUTOMATION = "macos-browser-automation-denied"

PROBLEM_HELP = {
    NO_AUTOMATION: (
        "Window titles unavailable: macOS has not allowed DayPaw to control "
        "\"System Events\". Open System Settings > Privacy & Security > Automation, "
        "find {python} and switch on \"System Events\". App names and idle time are "
        "still recorded."
    ),
    NO_ACCESSIBILITY: (
        "Window titles unavailable: DayPaw needs Accessibility permission. Open System "
        "Settings > Privacy & Security > Accessibility (or run `daypaw permissions`), click +, "
        "press Cmd+Shift+G, paste {python} and choose Open. App names and idle time are "
        "still recorded."
    ),
    NO_BROWSER_AUTOMATION: (
        "Page addresses unavailable: macOS has not allowed DayPaw to read the browser's "
        "current tab. Open System Settings > Privacy & Security > Automation, find {python} "
        "and switch on your browser. Window titles are still recorded."
    ),
    ELEVATED_WINDOW: (
        "A window owned by an administrator (elevated) process is in front; Windows does "
        "not let DayPaw read it, so it is recorded as \"unknown (elevated)\". Run DayPaw "
        "as administrator if you need those windows."
    ),
}


def permission_target() -> str:
    """What to add in System Settings: framework Pythons re-exec into Python.app,
    and that bundle is what macOS asks permission for."""
    app = Path(sys.base_prefix) / "Resources" / "Python.app"
    if sys.platform == "darwin" and app.exists():
        return str(app)
    return os.path.realpath(sys.executable)


def files_permission_target() -> str:
    """What needs Full Disk Access. For a Python inside another app, such as Xcode, macOS checks that app."""
    target = permission_target()
    outer = target.partition(".app/")[0] + ".app"
    return outer if outer != target and ".app/" in target else target


def problem_help(code: str) -> str:
    return PROBLEM_HELP.get(code, code).format(python=permission_target())


class Adapter(Protocol):
    lock_apps: frozenset

    def sample(self, ts: int) -> Sample: ...
