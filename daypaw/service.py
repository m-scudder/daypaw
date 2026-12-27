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
MENU_LABEL = f"{_LABELS}.menu"
OPEN_LABEL = f"{_LABELS}.open"
XCRUN = "/usr/bin/xcrun"
EXPORT_INTERVAL = 1800  # seconds between note exports
LAUNCHCTL = "/bin/launchctl"


def _brew_root(root: Path) -> Optional[Path]:
    """Homebrew keeps each version in its own folder; its opt link always leads to the current one."""
    if root.name == "libexec" and len(root.parents) > 3 and root.parents[1].name == "daypaw" and root.parents[2].name == "Cellar":
        return root.parents[3] / "opt" / "daypaw" / "libexec"
    return None


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BREW_ROOT = _brew_root(PROJECT_ROOT)
PROJECT_ROOT = BREW_ROOT or PROJECT_ROOT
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
    from . import __version__

    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "daypaw", "--data-dir", str(data_dir), "run"],
        "WorkingDirectory": str(PROJECT_ROOT),
        "EnvironmentVariables": {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONUNBUFFERED": "1",
                                 "DAYPAW_VERSION": __version__},
        "RunAtLoad": True,
        # `brew uninstall` can't stop this job, so without its files it stays quiet.
        "KeepAlive": {"PathState": {str(BREW_ROOT): True}} if BREW_ROOT else True,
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


def build_cat_plist(binary: Path, status_path: Path, sync_path: Path, every: int, stretch: int,
                    corner: bool = False) -> bytes:
    """The desktop cat: watches status.json and visits when something new is logged."""
    return plistlib.dumps({
        "Label": CAT_LABEL,
        "ProgramArguments": [str(binary), "--status", str(status_path), "--sync", str(sync_path),
                             "--every", str(every), "--stretch", str(stretch),
                             "--labels", _LABELS] + (["--corner"] if corner else []),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
    })


def _build(name: str, paths) -> Path:
    """The program for the desktop or menu bar cat: Homebrew has built it already, else build it now."""
    if BREW_ROOT:
        return BREW_ROOT / f"daypaw-{name}"
    binary = paths.root / f"daypaw-{name}"
    fresh = binary.with_name(f"daypaw-{name}.new")
    try:
        res = subprocess.run([XCRUN, "swiftc", "-O", "-o", str(fresh), str(Path(__file__).with_name(f"{name}.swift"))],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError("Could not build the cat. It needs Apple's command line tools "
                               "(xcode-select --install).\n" + res.stderr.strip()[-500:])
        os.replace(fresh, binary)
    finally:
        fresh.unlink(missing_ok=True)
    return binary


def start_cat(paths, every: int, stretch: int, corner: bool = False) -> Path:
    """Run the desktop cat now and at every login."""
    binary = _build("cat", paths)
    if not mac_is_loaded(OPEN_LABEL):  # for its Open Today; the menu bar cat shares it
        _load_agent(OPEN_LABEL, build_open_plist(sys.executable, paths.root))
    return _load_agent(CAT_LABEL, build_cat_plist(binary, paths.status, paths.accivelle, every, stretch, corner))


def _refresh_cat(paths) -> None:
    """After an update, a cat that is here gets the new program and keeps its settings."""
    plist = mac_plist_path(CAT_LABEL)
    if plist.exists():
        args = plistlib.loads(plist.read_bytes())["ProgramArguments"]
        start_cat(paths, *(int(args[args.index(name) + 1]) for name in ("--every", "--stretch")),
                  corner="--corner" in args)


def build_menu_plist(binary: Path, python: str, data_dir: Path) -> bytes:
    return plistlib.dumps({
        "Label": MENU_LABEL,
        "ProgramArguments": [str(binary), "--python", python, "--root", str(PROJECT_ROOT),
                             "--data", str(data_dir), "--labels", _LABELS],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
    })


def build_open_plist(python: str, data_dir: Path) -> bytes:
    """Shows what the menu asked for. launchd starts it, so macOS checks Python's permissions, not the menu's."""
    return plistlib.dumps({
        "Label": OPEN_LABEL,
        "ProgramArguments": [python, "-m", "daypaw", "--data-dir", str(data_dir), "show"],
        "WorkingDirectory": str(PROJECT_ROOT),
        "EnvironmentVariables": {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONUNBUFFERED": "1"},
        "ProcessType": "Interactive",
        "StandardErrorPath": str(data_dir / "open.err"),
    })


def command_path() -> Path:
    return BREW_ROOT.parent / "bin" / "daypaw" if BREW_ROOT else Path.home() / ".local" / "bin" / "daypaw"


def start_menu(paths) -> Path:
    """The cat in the menu bar, now and at every login."""
    binary = _build("menu", paths)
    setup = paths.root / "setup.command"  # opened in Terminal by the menu's "Fix This"
    setup.write_text(f'#!/bin/sh\nexec "{command_path()}" --data-dir "{paths.root}" setup\n', encoding="utf-8")
    setup.chmod(0o700)
    _load_agent(OPEN_LABEL, build_open_plist(sys.executable, paths.root))
    paths.menu_off.unlink(missing_ok=True)
    return _load_agent(MENU_LABEL, build_menu_plist(binary, sys.executable, paths.root))


def _stop_open(other: str) -> list[str]:
    """Both cats open notes through one job, so it stays while the other cat is here."""
    return [] if mac_plist_path(other).exists() else _unload_agent(OPEN_LABEL)


def stop_menu() -> list[str]:
    return _unload_agent(MENU_LABEL) + _stop_open(CAT_LABEL)


def installed_copy() -> dict:
    """The code folder and version the login item runs, or {}."""
    try:
        plist = plistlib.loads(mac_plist_path().read_bytes())
        return {"root": plist["WorkingDirectory"], "version": plist["EnvironmentVariables"].get("DAYPAW_VERSION")}
    except (OSError, KeyError, plistlib.InvalidFileException):
        return {}


def stop_cat() -> list[str]:
    return _unload_agent(CAT_LABEL) + _stop_open(MENU_LABEL)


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


def _remove_launcher() -> list[str]:
    launcher = Path.home() / ".local" / "bin" / "daypaw"
    if not launcher.exists() or "DayPaw command-line launcher" not in launcher.read_text(errors="replace"):
        return []
    launcher.unlink()
    return [f"Removed {launcher}"] + remove_from_path()


def _remove_app() -> list[str]:
    app = installed_app()
    if not app.is_dir() or (app / ".git").exists():
        return []
    shutil.rmtree(app.parent, ignore_errors=True)
    return [f"Removed {app.parent}"]


def install_mac(data_dir: Path) -> list[str]:
    from .paths import Paths

    python, paths = sys.executable, Paths(data_dir)
    plist = _load_agent(LABEL, build_plist(python, data_dir))
    notes = [f"Recorder installed as a login item: {plist}"]
    export = _load_agent(EXPORT_LABEL, build_export_plist(python, data_dir))
    notes.append(f"Notes are written every {EXPORT_INTERVAL // 60} minutes: {export}")
    if mac_plist_path(SYNC_LABEL).exists():  # only there once `daypaw connect` has succeeded
        notes.append(f"Accivelle sync runs every {EXPORT_INTERVAL // 60} minutes: {start_sync(data_dir)}")
    try:
        _refresh_cat(paths)
        if not paths.menu_off.exists():
            start_menu(paths)
            notes.append("The cat in your menu bar opens DayPaw's menu")
    except (RuntimeError, ValueError) as e:  # recording matters more than a cat
        notes.append(f"No cat for now: {e}")
    if BREW_ROOT:  # Homebrew has its own command; an older copy's would hide it
        return notes + _remove_launcher() + _remove_app()
    launcher = install_launcher(python)
    if launcher:
        notes.append(f"Command installed: {launcher} (run `daypaw open`)")
        if profile := add_to_path():
            notes.append(f"Added it to your PATH in {profile}: open a new Terminal window to use `daypaw`")
    return notes


def uninstall_mac() -> list[str]:
    notes = stop_menu() + _unload_agent(LABEL) + _unload_agent(EXPORT_LABEL) + _unload_agent(SYNC_LABEL) + stop_cat()
    notes += _remove_launcher()
    if PROJECT_ROOT == installed_app().resolve():
        notes += _remove_app()
    if BREW_ROOT:
        notes.append("To remove the program too: brew uninstall daypaw")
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
