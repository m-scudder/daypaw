"""macOS adapter.

- Front app: `path to frontmost application` via osascript (no permission needed).
- Window title: System Events via osascript (needs Automation + Accessibility).
- Idle seconds: CGEventSourceSecondsSinceLastEventType via ctypes (no permission).
- Browser page address: a second osascript call, only while a known browser is
  in front (needs Automation permission for that browser, asked once). Private
  and incognito windows are recorded as "Private window" with no address.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
from typing import Callable, Optional

from ..models import Sample
from ..web import clean_url
from .base import NO_ACCESSIBILITY, NO_AUTOMATION, NO_BROWSER_AUTOMATION, AdapterError

OSASCRIPT = "/usr/bin/osascript"
CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
K_CG_EVENT_SOURCE_STATE_HID = 1
K_CG_ANY_INPUT_EVENT_TYPE = 0xFFFFFFFF

# Prints four lines: app path, accessibility flag, error number, window title.
SCRIPT = r'''
set appPath to ""
try
    set appPath to POSIX path of (path to frontmost application)
end try
set axOK to "0"
set errCode to ""
set winTitle to ""
try
    tell application "System Events"
        if UI elements enabled then
            set axOK to "1"
            set p to first application process whose frontmost is true
            try
                set t to name of front window of p
                if t is not missing value then set winTitle to t
            end try
        end if
    end tell
on error errMsg number errNum
    set errCode to errNum as text
end try
return appPath & linefeed & axOK & linefeed & errCode & linefeed & winTitle
'''

# Error numbers meaning "not allowed to send Apple events to System Events".
AUTOMATION_DENIED = {"-1743", "-10004"}
ACCESSIBILITY_DENIED = {"-25211", "-1719"}


# App name -> AppleScript for (kind of window, address of the current tab).
_CHROMIUM = '''
tell application "{app}"
    if (count of windows) is 0 then return "none"
    set w to front window
    try
        if mode of w is "incognito" then return "private"
    end try
    return "ok" & linefeed & (URL of active tab of w)
end tell
'''
_SAFARI = '''
tell application "{app}"
    if (count of windows) is 0 then return "none"
    return "ok" & linefeed & (URL of current tab of front window)
end tell
'''
BROWSERS = {
    "Google Chrome": _CHROMIUM, "Google Chrome Beta": _CHROMIUM, "Chromium": _CHROMIUM,
    "Brave Browser": _CHROMIUM, "Microsoft Edge": _CHROMIUM, "Vivaldi": _CHROMIUM,
    "Arc": _CHROMIUM, "Safari": _SAFARI, "Safari Technology Preview": _SAFARI,
}
PRIVATE_TITLE = "Private window"


def _run_osascript(timeout: float = 4.0, script: str = SCRIPT) -> str:
    try:
        result = subprocess.run(
            [OSASCRIPT, "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise AdapterError("osascript timed out") from None
    except OSError as e:
        raise AdapterError(f"cannot run osascript: {e.strerror}") from None
    if result.returncode != 0:
        err = result.stderr or ""
        code = err.rsplit("(", 1)[-1].rstrip(")\n ") if "(" in err else ""
        raise AdapterError(f"osascript exited with status {result.returncode}", code)
    return result.stdout


def _browser_runner(app: str) -> str:
    """Returns 'ok\\n<url>', 'private', 'none' or 'denied'."""
    try:
        return _run_osascript(2.0, BROWSERS[app].format(app=app))
    except AdapterError as e:
        if len(e.args) > 1 and e.args[1] in AUTOMATION_DENIED:
            return "denied"
        return "none"


def parse_browser(text: str) -> tuple[str, bool, bool]:
    """(url, private, denied)."""
    lines = (text or "").strip().split("\n")
    kind = lines[0].strip()
    if kind == "private":
        return "", True, False
    if kind == "denied":
        return "", False, True
    if kind == "ok" and len(lines) > 1:
        return clean_url(lines[1].strip()), False, False
    return "", False, False


def _load_idle_fn() -> Callable[[], float]:
    try:
        cg = ctypes.CDLL(CORE_GRAPHICS)
        fn = cg.CGEventSourceSecondsSinceLastEventType
    except (OSError, AttributeError) as e:
        raise AdapterError(f"cannot load CoreGraphics: {e}") from None
    fn.restype = ctypes.c_double
    fn.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    return lambda: float(fn(K_CG_EVENT_SOURCE_STATE_HID, K_CG_ANY_INPUT_EVENT_TYPE))


def app_name_from_path(path: str) -> str:
    path = (path or "").strip().rstrip("/")
    if not path:
        return "unknown"
    name = os.path.basename(path)
    return name[:-4] if name.endswith(".app") else name


def parse_output(text: str) -> tuple[str, str, frozenset]:
    lines = text.rstrip("\n").split("\n")
    lines += [""] * (4 - len(lines))
    app_path, ax_ok, err, title = lines[0], lines[1], lines[2].strip(), "\n".join(lines[3:]).strip()
    problems = set()
    if err in AUTOMATION_DENIED:
        problems.add(NO_AUTOMATION)
    elif err in ACCESSIBILITY_DENIED or (not err and ax_ok.strip() != "1"):
        problems.add(NO_ACCESSIBILITY)
    if problems:
        title = ""
    return app_name_from_path(app_path), title, frozenset(problems)


class MacAdapter:
    lock_apps = frozenset({"loginwindow", "ScreenSaverEngine"})

    def __init__(self, runner: Optional[Callable[[], str]] = None, idle_fn: Optional[Callable[[], float]] = None,
                 browser_runner: Optional[Callable[[str], str]] = None):
        self._runner = runner or _run_osascript
        self._idle_fn = idle_fn or _load_idle_fn()
        self._browser_runner = browser_runner or _browser_runner

    def sample(self, ts: int) -> Sample:
        app, title, problems = parse_output(self._runner())
        url = ""
        if app in BROWSERS and not problems:
            url, private, denied = parse_browser(self._browser_runner(app))
            if private:
                title = PRIVATE_TITLE
            if denied:
                problems = problems | {NO_BROWSER_AUTOMATION}
        idle = self._idle_fn()
        if not (idle >= 0):  # NaN or negative from a confused event source
            idle = 0.0
        return Sample(ts=int(ts), app=app, title=title, idle_seconds=idle, problems=problems, url=url)
