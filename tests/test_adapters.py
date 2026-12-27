"""Adapters with every OS call mocked: no osascript, no CoreGraphics, no win32."""

import ctypes
import json
import tempfile
import unittest
from pathlib import Path

from daypaw.adapters.base import ELEVATED_WINDOW, NO_ACCESSIBILITY, NO_AUTOMATION, AdapterError
from daypaw.adapters.macos import MacAdapter, app_name_from_path, parse_document, parse_output
from daypaw.gitwork import ProjectFinder
from daypaw.adapters.windows import WindowsAdapter, exe_display_name


class MacAdapterTests(unittest.TestCase):
    def make(self, output, idle=3.0):
        return MacAdapter(runner=lambda: output, idle_fn=lambda: idle)

    def test_normal_reading(self):
        s = self.make("/Applications/Google Chrome.app/\n1\n\nInbox — Mail\n").sample(100)
        self.assertEqual((s.app, s.title, s.idle_seconds, s.problems), ("Google Chrome", "Inbox — Mail", 3.0, frozenset()))

    def test_automation_denied(self):
        s = self.make("/System/Applications/Notes.app/\n0\n-1743\n\n").sample(1)
        self.assertEqual(s.app, "Notes")
        self.assertEqual(s.title, "")
        self.assertEqual(s.problems, {NO_AUTOMATION})

    def test_accessibility_denied(self):
        s = self.make("/Applications/Safari.app/\n0\n\n\n").sample(1)
        self.assertEqual(s.problems, {NO_ACCESSIBILITY})
        self.assertEqual(s.title, "")

    def test_window_without_title(self):
        s = self.make("/Applications/Finder.app/\n1\n\n\n").sample(1)
        self.assertEqual((s.app, s.title, s.problems), ("Finder", "", frozenset()))

    def test_runner_failure_raises_adapter_error(self):
        def boom():
            raise AdapterError("osascript timed out")

        with self.assertRaises(AdapterError):
            MacAdapter(runner=boom, idle_fn=lambda: 0).sample(1)

    def test_nan_idle_becomes_zero(self):
        self.assertEqual(self.make("/A.app/\n1\n\nx\n", idle=float("nan")).sample(1).idle_seconds, 0.0)

    def test_helpers(self):
        self.assertEqual(app_name_from_path(""), "unknown")
        self.assertEqual(app_name_from_path("/usr/local/bin/tool"), "tool")
        self.assertEqual(parse_output("")[0], "unknown")


class FakeUser32:
    def __init__(self, hwnd=42, title="Report.docx - Word", pid=1234, last_input=1000):
        self.hwnd, self.title, self.pid, self.last_input = hwnd, title, pid, last_input

    def GetForegroundWindow(self):
        return self.hwnd

    def GetWindowTextLengthW(self, hwnd):
        return len(self.title)

    def GetWindowTextW(self, hwnd, buf, n):
        buf.value = self.title[: n - 1]
        return len(buf.value)

    def GetWindowThreadProcessId(self, hwnd, pid_ref):
        pid_ref._obj.value = self.pid
        return 1

    def GetLastInputInfo(self, info_ref):
        info_ref._obj.dwTime = self.last_input
        return 1


class FakeKernel32:
    def __init__(self, path=r"C:\Program Files\Microsoft Office\WINWORD.EXE", tick=6000, can_open=True):
        self.path, self.tick, self.can_open = path, tick, can_open
        self.closed = 0

    def OpenProcess(self, access, inherit, pid):
        return 99 if self.can_open else 0

    def QueryFullProcessImageNameW(self, handle, flags, buf, size_ref):
        buf.value = self.path
        return 1

    def CloseHandle(self, handle):
        self.closed += 1
        return 1

    def GetTickCount(self):
        return self.tick


class WindowsAdapterTests(unittest.TestCase):
    def test_normal_reading(self):
        k = FakeKernel32()
        s = WindowsAdapter(FakeUser32(), k).sample(5)
        self.assertEqual((s.app, s.title, s.idle_seconds), ("WINWORD", "Report.docx - Word", 5.0))
        self.assertEqual(k.closed, 1)

    def test_elevated_process(self):
        s = WindowsAdapter(FakeUser32(), FakeKernel32(can_open=False)).sample(5)
        self.assertEqual(s.app, "unknown (elevated)")
        self.assertEqual(s.problems, {ELEVATED_WINDOW})

    def test_no_foreground_window(self):
        s = WindowsAdapter(FakeUser32(hwnd=0), FakeKernel32()).sample(5)
        self.assertEqual((s.app, s.title), ("unknown", ""))

    def test_tick_count_wraparound(self):
        s = WindowsAdapter(FakeUser32(last_input=0xFFFFFF00), FakeKernel32(tick=0x100)).sample(5)
        self.assertAlmostEqual(s.idle_seconds, 0x200 / 1000.0)

    def test_exe_display_name(self):
        self.assertEqual(exe_display_name(r"C:\x\chrome.exe"), "chrome")
        self.assertEqual(exe_display_name(""), "unknown")


class ProjectFolderTests(unittest.TestCase):
    def test_only_the_project_folder_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "repos.json"
            find = ProjectFinder(cache)
            self.assertEqual(find("/me/code/shop/a.py"), "")  # no list yet
            cache.write_text(json.dumps({"repos": ["/me/code", "/me/code/my shop"]}))
            out = "/Applications/Code.app/\n1||file:///me/code/my%20shop/src/secret.py\n\nsecret.py — Untitled (Workspace)\n"
            s = MacAdapter(runner=lambda: out, idle_fn=lambda: 0, project_of=find).sample(1)
            self.assertEqual((s.url, s.title), ("project:/me/code/my shop", "secret.py — Untitled (Workspace)"))
            self.assertEqual(find("/me/code/my shop"), "project:/me/code/my shop")
            self.assertEqual(find("/me/code2/a.py"), "")
            cache.write_text("{broken")
            self.assertEqual(find("/me/code/x"), "project:/me/code")

    def test_documents_that_are_not_files_are_ignored(self):
        for second in ("1", "1|", "1||", "1||https://example.com/a", "1|no-window|"):
            self.assertEqual(parse_document(f"/A.app/\n{second}\n\nt\n"), "")


if __name__ == "__main__":
    unittest.main()
