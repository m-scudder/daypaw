"""Start DayPaw at login: a LaunchAgent on macOS, a Startup-folder script on Windows.
Also a single-instance lock so two recorders never write at once."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

_LABELS = os.environ.get("DAYPAW_LABEL", "com.daypaw")  # changed only to test an install beside a real one
LABEL = f"{_LABELS}.recorder"
EXPORT_LABEL = f"{_LABELS}.export"
SYNC_LABEL = f"{_LABELS}.accivelle"
CAT_LABEL = f"{_LABELS}.cat"
XCRUN = "/usr/bin/xcrun"
EXPORT_INTERVAL = 1800  # seconds between note exports
LAUNCHCTL = "/bin/launchctl"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PATH_LINE = 'export PATH="$HOME/.local/bin:$PATH"  # added by DayPaw'


# -- single instance ---------------------------------------------------------

class AlreadyRunning(Exception):
    pass


class SingleInstance:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._f = None

    def acquire(self) -> "SingleInstance":
        self._f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            self._f = None
            raise AlreadyRunning("Another DayPaw recorder is already running.") from None
        return self

    def release(self) -> None:
        if self._f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
        finally:
            self._f.close()
            self._f = None


def recorder_running(lock_path: Path) -> bool:
    probe = SingleInstance(lock_path)
    try:
        probe.acquire()
    except AlreadyRunning:
        return True
    probe.release()
    return False


# -- macOS -------------------------------------------------------------------

def mac_plist_path(label: str = LABEL) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def build_plist(python: str, data_dir: Path) -> bytes:
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "daypaw", "--data-dir", str(data_dir), "run"],
        "WorkingDirectory": str(PROJECT_ROOT),
        "EnvironmentVariables": {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Interactive",
        "StandardOutPath": str(data_dir / "launchd.out"),
        "StandardErrorPath": str(data_dir / "launchd.err"),
    })


def build_export_plist(python: str, data_dir: Path) -> bytes:
    """Write the notes every 30 minutes and at login (catches up missed days)."""
    return plistlib.dumps({
        "Label": EXPORT_LABEL,
        "ProgramArguments": [python, "-m", "daypaw", "--data-dir", str(data_dir), "export"],
        "WorkingDirectory": str(PROJECT_ROOT),
        "EnvironmentVariables": {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "StartInterval": EXPORT_INTERVAL,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(data_dir / "export.out"),
        "StandardErrorPath": str(data_dir / "export.err"),
    })


def build_sync_plist(python: str, data_dir: Path) -> bytes:
    """Copy finished notes to Accivelle. Its own process: the only one allowed online."""
    return plistlib.dumps({
        "Label": SYNC_LABEL,
        "ProgramArguments": [python, "-m", "daypaw", "--data-dir", str(data_dir), "sync"],
        "WorkingDirectory": str(PROJECT_ROOT),
        "EnvironmentVariables": {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "StartInterval": EXPORT_INTERVAL,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(data_dir / "sync.out"),
        "StandardErrorPath": str(data_dir / "sync.err"),
    })


def start_sync(data_dir: Path) -> Path:
    return _load_agent(SYNC_LABEL, build_sync_plist(sys.executable, data_dir))


def sync_now() -> bool:
    """Ask the background job to sync right away. False if it isn't installed."""
    return _launchctl("kickstart", f"gui/{os.getuid()}/{SYNC_LABEL}").returncode == 0


def export_now() -> bool:
    return _launchctl("kickstart", f"gui/{os.getuid()}/{EXPORT_LABEL}").returncode == 0


def is_export_job() -> bool:
    """True in the scheduled job, which macOS gives other folder permissions than a Terminal."""
    return os.environ.get("XPC_SERVICE_NAME", "").endswith("daypaw.export")


def stop_sync() -> list[str]:
    return _unload_agent(SYNC_LABEL)


def build_cat_plist(binary: Path, status_path: Path, sync_path: Path, every: int, stretch: int) -> bytes:
    """The desktop cat: watches status.json and visits when something new is logged."""
    return plistlib.dumps({
        "Label": CAT_LABEL,
        "ProgramArguments": [str(binary), "--status", str(status_path), "--sync", str(sync_path),
                             "--every", str(every), "--stretch", str(stretch)],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
    })


def start_cat(paths, every: int, stretch: int) -> Path:
    """Build the cat from source, then run it now and at every login."""
    binary = paths.root / "daypaw-cat"
    fresh = binary.with_name("daypaw-cat.new")
    try:
        res = subprocess.run([XCRUN, "swiftc", "-O", "-o", str(fresh), str(Path(__file__).with_name("cat.swift"))],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError("Could not build the cat. It needs Apple's command line tools "
                               "(xcode-select --install).\n" + res.stderr.strip()[-500:])
        os.replace(fresh, binary)
    finally:
        fresh.unlink(missing_ok=True)
    return _load_agent(CAT_LABEL, build_cat_plist(binary, paths.status, paths.accivelle, every, stretch))


def stop_cat() -> list[str]:
    return _unload_agent(CAT_LABEL)


def call_cat(signal: str) -> bool:
    return _launchctl("kill", signal, f"gui/{os.getuid()}/{CAT_LABEL}").returncode == 0


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([LAUNCHCTL, *args], capture_output=True, text=True)


def mac_is_loaded(label: str = LABEL) -> bool:
    return _launchctl("print", f"gui/{os.getuid()}/{label}").returncode == 0


def _wait_unloaded(label: str, seconds: float = 15.0) -> None:
    deadline = time.monotonic() + seconds
    while mac_is_loaded(label) and time.monotonic() < deadline:
        time.sleep(0.25)


def _load_agent(label: str, plist_bytes: bytes) -> Path:
    plist = mac_plist_path(label)
    plist.parent.mkdir(parents=True, exist_ok=True)
    if mac_is_loaded(label):
        _launchctl("bootout", f"gui/{os.getuid()}/{label}")
        _wait_unloaded(label)  # bootout finishes in the background
    plist.write_bytes(plist_bytes)
    res = None
    for _ in range(20):  # bootstrap can still fail with error 5 for a moment
        res = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
        if res.returncode == 0:
            break
        time.sleep(0.5)
    if not mac_is_loaded(label):
        err = (res.stderr.strip() if res else "") or (res.returncode if res else "?")
        raise RuntimeError(f"launchctl could not start {label}: {err}")
    return plist


def _unload_agent(label: str) -> list[str]:
    notes = []
    if mac_is_loaded(label):
        _launchctl("bootout", f"gui/{os.getuid()}/{label}")
        notes.append(f"Stopped {label}.")
    plist = mac_plist_path(label)
    if plist.exists():
        plist.unlink()
        notes.append(f"Removed {plist}")
    return notes


def launcher_script(python: str) -> str:
    # Not `-m daypaw`: that would look for code in the current folder before DayPaw's own.
    start = "import sys; sys.path.pop(0); from daypaw.cli import main; sys.exit(main())"
    return (
        "#!/bin/sh\n"
        "# DayPaw command-line launcher (created by `daypaw install`).\n"
        f'PYTHONPATH="{PROJECT_ROOT}${{PYTHONPATH:+:$PYTHONPATH}}" exec "{python}" -c "{start}" "$@"\n'
    )


def installed_app() -> Path:
    """Where install.sh puts DayPaw. A copy anywhere else is someone's own checkout."""
    return Path.home() / ".daypaw" / "app"


def _profile() -> Path:
    shell = os.path.basename(os.environ.get("SHELL", "zsh"))
    return Path.home() / (".bash_profile" if shell == "bash" else ".zprofile")


def add_to_path() -> Optional[Path]:
    """Let new Terminal windows find ~/.local/bin. The file changed, or None if it wasn't needed."""
    if str(Path.home() / ".local" / "bin") in os.environ.get("PATH", "").split(os.pathsep):
        return None
    profile = _profile()
    text = profile.read_text(encoding="utf-8", errors="surrogateescape") if profile.exists() else ""
    if PATH_LINE in text:
        return None
    with open(profile, "a", encoding="utf-8") as f:
        f.write(("" if not text or text.endswith("\n") else "\n") + PATH_LINE + "\n")
    return profile


def remove_from_path() -> list[str]:
    notes = []
    for name in (".zprofile", ".bash_profile"):
        profile = Path.home() / name
        if not profile.exists():
            continue
        text = profile.read_text(encoding="utf-8", errors="surrogateescape")
        if PATH_LINE + "\n" in text:
            profile.write_text(text.replace(PATH_LINE + "\n", ""), encoding="utf-8", errors="surrogateescape")
            notes.append(f"Removed DayPaw's line from {profile}")
    return notes


def install_launcher(python: str) -> Optional[Path]:
    """Put a `daypaw` command in ~/.local/bin."""
    bin_dir = Path.home() / ".local" / "bin"
    target = bin_dir / "daypaw"
    script = launcher_script(python)
    if target.exists() and "DayPaw command-line launcher" not in target.read_text(errors="replace"):
        return None  # someone else's file; leave it alone
    bin_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(script)
    target.chmod(0o755)
    return target


def install_mac(data_dir: Path) -> list[str]:
    python = sys.executable
    plist = _load_agent(LABEL, build_plist(python, data_dir))
    notes = [f"Recorder installed as a login item: {plist}"]
    export = _load_agent(EXPORT_LABEL, build_export_plist(python, data_dir))
    notes.append(f"Notes are written every {EXPORT_INTERVAL // 60} minutes: {export}")
    if mac_plist_path(SYNC_LABEL).exists():  # only there once `daypaw connect` has succeeded
        notes.append(f"Accivelle sync runs every {EXPORT_INTERVAL // 60} minutes: {start_sync(data_dir)}")
    launcher = install_launcher(python)
    if launcher:
        notes.append(f"Command installed: {launcher} (run `daypaw open`)")
        if profile := add_to_path():
            notes.append(f"Added it to your PATH in {profile}: open a new Terminal window to use `daypaw`")
    return notes


def uninstall_mac() -> list[str]:
    notes = _unload_agent(LABEL) + _unload_agent(EXPORT_LABEL) + _unload_agent(SYNC_LABEL) + stop_cat()
    launcher = Path.home() / ".local" / "bin" / "daypaw"
    if launcher.exists() and "DayPaw command-line launcher" in launcher.read_text(errors="replace"):
        launcher.unlink()
        notes.append(f"Removed {launcher}")
        notes += remove_from_path()
    app = installed_app()
    if app.is_dir() and not (app / ".git").exists() and PROJECT_ROOT == app.resolve():
        shutil.rmtree(app.parent, ignore_errors=True)
        notes.append(f"Removed {app.parent}")
    return notes or ["DayPaw was not installed."]


# -- Windows -------------------------------------------------------------------

def windows_startup_script() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "DayPaw.cmd"


def windows_pythonw() -> str:
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return str(candidate) if candidate.exists() else sys.executable


def install_windows(data_dir: Path) -> list[str]:
    pythonw = windows_pythonw()
    script = windows_startup_script()
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        "@echo off\r\n"
        f'set "PYTHONPATH={PROJECT_ROOT}"\r\n'
        f'start "" "{pythonw}" -m daypaw --data-dir "{data_dir}" run\r\n'
    )
    env = dict(os.environ, PYTHONPATH=str(PROJECT_ROOT))
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([pythonw, "-m", "daypaw", "--data-dir", str(data_dir), "run"],
                     env=env, cwd=str(PROJECT_ROOT), creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return [f"Recorder starts at login via {script}", "Recorder started now.",
            f'Run reports with: python -m daypaw today  (from {PROJECT_ROOT})']


def uninstall_windows() -> list[str]:
    script = windows_startup_script()
    if script.exists():
        script.unlink()
        return [f"Removed {script}. Stop the running recorder from Task Manager (pythonw.exe) or sign out."]
    return ["DayPaw was not installed."]
