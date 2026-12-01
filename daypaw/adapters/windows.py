"""Windows adapter, entirely through ctypes (user32 + kernel32).

- Front window: GetForegroundWindow + GetWindowTextW.
- App: GetWindowThreadProcessId + OpenProcess + QueryFullProcessImageNameW.
  Windows owned by elevated processes cannot be opened without admin rights;
  they are recorded as "unknown (elevated)".
- Idle seconds: GetLastInputInfo vs GetTickCount (wrap-around safe).
"""

from __future__ import annotations

import ctypes
import ntpath
from ctypes import wintypes

from ..models import Sample
from .base import ELEVATED_WINDOW

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _load_dlls():
    user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetTickCount.restype = wintypes.DWORD
    return user32, kernel32


def exe_display_name(path: str) -> str:
    name = ntpath.basename(path or "")
    if not name:
        return "unknown"
    return name[:-4] if name.lower().endswith(".exe") else name


class WindowsAdapter:
    lock_apps = frozenset({"LockApp", "LogonUI"})

    def __init__(self, user32=None, kernel32=None):
        if user32 is None or kernel32 is None:
            user32, kernel32 = _load_dlls()
        self.user32 = user32
        self.kernel32 = kernel32

    def _window_title(self, hwnd) -> str:
        length = self.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def _process_name(self, hwnd) -> tuple[str, set]:
        pid = wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return "unknown", set()
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return "unknown (elevated)", {ELEVATED_WINDOW}
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return "unknown (elevated)", {ELEVATED_WINDOW}
            return exe_display_name(buf.value), set()
        finally:
            self.kernel32.CloseHandle(handle)

    def _idle_seconds(self) -> float:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not self.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        now = int(self.kernel32.GetTickCount())
        return ((now - int(info.dwTime)) & 0xFFFFFFFF) / 1000.0

    def sample(self, ts: int) -> Sample:
        hwnd = self.user32.GetForegroundWindow()
        problems: set = set()
        if not hwnd:
            # No foreground window: secure desktop (UAC prompt, Ctrl+Alt+Del) or switching.
            app, title = "unknown", ""
        else:
            title = self._window_title(hwnd)
            app, problems = self._process_name(hwnd)
        return Sample(ts=int(ts), app=app, title=title, idle_seconds=self._idle_seconds(),
                      problems=frozenset(problems))
