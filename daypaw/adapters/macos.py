"""macOS adapter.

- Front app: `path to frontmost application` via osascript (no permission needed).
- Window title: System Events via osascript (needs Automation + Accessibility).
- Project folder: the open file's path, which macOS keeps for a window (the icon in
  its title bar). Only the project it belongs to is kept, never the file.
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
from urllib.parse import unquote, urlsplit  # parsing only; no network

from ..models import Sample
from ..privacy import PRIVATE_TITLE
from ..web import clean_url
from .base import NO_ACCESSIBILITY, NO_AUTOMATION, NO_BROWSER_AUTOMATION, AdapterError

OSASCRIPT = "/usr/bin/osascript"
CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
K_CG_EVENT_SOURCE_STATE_HID = 1
K_CG_ANY_INPUT_EVENT_TYPE = 0xFFFFFFFF

# Prints four lines: app path, "<accessibility flag>|<why the title is empty>|<open
# file as file://>", error number, window title. The title is tried three ways, because apps differ
# in which one they fill in: the focused window's AXTitle, the front window's
# name, then the first window's name. Electron apps get asked to turn their
# accessibility on (AXManualAccessibility) and are tried once more.
SCRIPT = r'''
set appPath to ""
try
    set appPath to POSIX path of (path to frontmost application)
end try
set axOK to "0"
set why to ""
set errCode to ""
set winTitle to ""
set doc to ""
try
    tell application "System Events"
        if UI elements enabled then
            set axOK to "1"
            set p to first application process whose frontmost is true
            try
                set t to value of attribute "AXTitle" of (value of attribute "AXFocusedWindow" of p)
                if t is not missing value then set winTitle to t
            end try
            try
                set t to value of attribute "AXDocument" of (value of attribute "AXFocusedWindow" of p)
                if t is not missing value then set doc to t
            end try
            if winTitle is "" then
                try
                    set t to name of front window of p
                    if t is not missing value then set winTitle to t
                end try
            end if
            if winTitle is "" then
                try
                    set t to name of window 1 of p
                    if t is not missing value then set winTitle to t
                end try
            end if
            if winTitle is "" then
                -- Electron apps (Slack, Teams, Discord...) expose their windows to
                -- Accessibility only after being asked to; other apps ignore this.
                try
                    set value of attribute "AXManualAccessibility" of p to true
                    set t to value of attribute "AXTitle" of (value of attribute "AXFocusedWindow" of p)
                    if t is not missing value then set winTitle to t
                end try
            end if
            if winTitle is "" then
                try
                    if (count of windows of p) is 0 then
                        set why to "no-window"
                    else
                        set why to "no-title"
                    end if
                end try
            end if
        end if
    end tell
on error errMsg number errNum
    set errCode to errNum as text
end try
return appPath & linefeed & axOK & "|" & why & "|" & doc & linefeed & errCode & linefeed & winTitle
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
    set tabTitle to ""
    try
        set tabTitle to title of active tab of w
    end try
    return "ok" & linefeed & (URL of active tab of w) & linefeed & tabTitle
end tell
'''
_SAFARI = '''
tell application "{app}"
    if (count of windows) is 0 then return "none"
    set tabTitle to ""
    try
        set tabTitle to name of current tab of front window
    end try
    return "ok" & linefeed & (URL of current tab of front window) & linefeed & tabTitle
end tell
'''
BROWSERS = {
    "Google Chrome": _CHROMIUM, "Google Chrome Beta": _CHROMIUM, "Chromium": _CHROMIUM,
    "Brave Browser": _CHROMIUM, "Microsoft Edge": _CHROMIUM, "Vivaldi": _CHROMIUM,
    "Arc": _CHROMIUM, "Safari": _SAFARI, "Safari Technology Preview": _SAFARI,
}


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


def parse_browser(text: str) -> tuple[str, bool, bool, str]:
    """(url, private, denied, tab title)."""
    lines = (text or "").strip().split("\n")
    kind = lines[0].strip()
    if kind == "private":
        return "", True, False, ""
    if kind == "denied":
        return "", False, True, ""
    if kind == "ok" and len(lines) > 1:
        return clean_url(lines[1].strip()), False, False, " ".join(lines[2:]).strip()
    return "", False, False, ""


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


def parse_output(text: str) -> tuple[str, str, frozenset, str]:
    """(app, title, problems, why the title is empty)."""
    lines = text.rstrip("\n").split("\n")
    lines += [""] * (4 - len(lines))
    app_path, ax_ok, err, title = lines[0], lines[1], lines[2].strip(), "\n".join(lines[3:]).strip()
    ax_ok, _, why = ax_ok.partition("|")
    why = why.partition("|")[0].strip()
    problems = set()
    if err in AUTOMATION_DENIED:
        problems.add(NO_AUTOMATION)
    elif err in ACCESSIBILITY_DENIED or (not err and ax_ok.strip() != "1"):
        problems.add(NO_ACCESSIBILITY)
    if problems:
        title, why = "", ""
    if title:
        why = ""
    elif not why and not problems:
        why = "no-title"
    return app_name_from_path(app_path), title, frozenset(problems), why


def parse_document(text: str) -> str:
    """Path of the file or folder the front window shows, or ''."""
    parts = (text.split("\n") + ["", ""])[1].split("|", 2)
    url = parts[2].strip() if len(parts) == 3 else ""
    if not url.startswith("file://"):
        return ""
    return unquote(urlsplit(url).path).rstrip("/")


class MacAdapter:
    lock_apps = frozenset({"loginwindow", "ScreenSaverEngine"})

    def __init__(self, runner: Optional[Callable[[], str]] = None, idle_fn: Optional[Callable[[], float]] = None,
                 browser_runner: Optional[Callable[[str], str]] = None,
                 project_of: Optional[Callable[[str], str]] = None):
        self._runner = runner or _run_osascript
        self._idle_fn = idle_fn or _load_idle_fn()
        self._browser_runner = browser_runner or _browser_runner
        self._project_of = project_of or (lambda path: "")

    def sample(self, ts: int) -> Sample:
        output = self._runner()
        app, title, problems, why = parse_output(output)
        document = parse_document(output)
        url = self._project_of(document) if document and app not in BROWSERS else ""
        if app in BROWSERS and not problems:
            url, private, denied, tab_title = parse_browser(self._browser_runner(app))
            if private:
                title, why = PRIVATE_TITLE, ""
            elif not title and tab_title:
                title, why = tab_title, ""  # the browser knows its tab title even when AX doesn't
            if denied:
                problems = problems | {NO_BROWSER_AUTOMATION}
        idle = self._idle_fn()
        if not (idle >= 0):  # NaN or negative from a confused event source
            idle = 0.0
        return Sample(ts=int(ts), app=app, title=title, idle_seconds=idle, problems=problems, url=url,
                      title_gap=why)
