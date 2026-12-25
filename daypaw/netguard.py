"""Runtime enforcement of what may leave this machine.

DayPaw installs a Python audit hook (PEP 578) at the start of every command.
The hook runs *before* the operation, so a blocked call never sends a byte:

- `offline` mode (recording, reports): every IP socket, DNS lookup and URL
  open is refused.
- `loopback` mode (local Ollama summary only): connections are allowed to
  127.0.0.1 / ::1 and nothing else; DNS is refused except for "localhost".
- `accivelle` mode (`daypaw sync` only): connections are allowed to
  ACCIVELLE_HOST on port 443 and nothing else. Its addresses are looked up
  once, before the hook starts; after that DNS is refused too.
- `accivelle-sign-in` mode (`daypaw connect` only): the same, plus 127.0.0.1,
  where the browser returns after you approve DayPaw.

Subprocesses are limited to an explicit allow-list of executables
(osascript for macOS window titles, launchctl for install, ollama to start
the local server). Audit hooks cannot be removed once installed.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import sys
from typing import Iterable

OFFLINE = "offline"
LOOPBACK = "loopback"
ACCIVELLE = "accivelle"
ACCIVELLE_SIGN_IN = "accivelle-sign-in"

ACCIVELLE_HOST = "accivelle.whomayank.com"  # fixed here so no setting can redirect notes

LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
_IP_FAMILIES = {socket.AF_INET, socket.AF_INET6}

_installed = False


class NetworkBlocked(PermissionError):
    pass


def is_loopback_host(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    host = host.strip("[]")
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def make_hook(mode: str, allowed_executables: Iterable[str] = (), pinned: Iterable[str] = ()):
    allowed = {_real(p) for p in allowed_executables if p}
    pinned = frozenset(pinned) if mode in (ACCIVELLE, ACCIVELLE_SIGN_IN) else frozenset()
    local_ok = mode in (LOOPBACK, ACCIVELLE_SIGN_IN)
    sockets_ok = local_ok or bool(pinned)

    def check_address(address, what):
        if isinstance(address, (str, bytes)):  # AF_UNIX path: local only
            return
        host = address[0] if isinstance(address, tuple) and address else None
        if local_ok and is_loopback_host(host):
            return
        if what == "connection" and host in pinned and address[1] == 443:
            return
        raise NetworkBlocked(f"DayPaw blocked a {what} to a non-local address")

    def check_exec(path):
        if path is None:
            raise PermissionError("DayPaw blocked starting an unnamed program")
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        path = str(path)
        if not os.path.isabs(path):
            found = shutil.which(path)
            path = found or path
        if _real(path) not in allowed:
            raise PermissionError(f"DayPaw blocked starting a program not on its allow-list: {os.path.basename(path)}")

    def hook(event, args):
        if event == "socket.__new__":
            family = args[1]
            if family in _IP_FAMILIES and not sockets_ok:
                raise NetworkBlocked("DayPaw is offline: network sockets are disabled")
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            check_address(args[1], "connection")
        elif event == "socket.bind":
            check_address(args[1], "bind")
        elif event == "socket.getaddrinfo":
            if not ((local_ok and is_loopback_host(args[0])) or args[0] in pinned):
                raise NetworkBlocked("DayPaw blocked a DNS lookup")
        elif event in ("socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr", "socket.getnameinfo"):
            target = args[0]
            if isinstance(target, tuple):
                target = target[0]
            if not (local_ok and is_loopback_host(target)):
                raise NetworkBlocked("DayPaw blocked a DNS lookup")
        elif event == "http.client.connect":
            if not (local_ok and is_loopback_host(args[1])):
                raise NetworkBlocked("DayPaw blocked an HTTP connection to a non-local host")
        elif event in ("urllib.Request", "ftplib.connect", "smtplib.connect", "poplib.connect",
                       "imaplib.open", "nntplib.connect", "telnetlib.Telnet.open", "webbrowser.open"):
            raise NetworkBlocked(f"DayPaw blocked {event}")
        elif event == "subprocess.Popen":
            executable, popen_args = args[0], args[1]
            if executable is None:
                if isinstance(popen_args, (list, tuple)) and popen_args:
                    executable = popen_args[0]
                elif isinstance(popen_args, (str, bytes)):
                    executable = popen_args
            check_exec(executable)
        elif event == "os.posix_spawn":
            check_exec(args[0])
        elif event in ("os.system", "os.exec", "os.spawn", "os.startfile", "os.fork", "os.forkpty"):
            raise PermissionError(f"DayPaw blocked {event}")

    return hook


def install(mode: str = OFFLINE, allowed_executables: Iterable[str] = ()) -> list[str]:
    """Install the guard once per process. Later calls are ignored.

    Returns the addresses an Accivelle mode may connect to: empty when they
    could not be looked up (no internet), in which case nothing is reachable."""
    global _installed
    if _installed:
        return []
    if mode not in (OFFLINE, LOOPBACK, ACCIVELLE, ACCIVELLE_SIGN_IN):
        raise ValueError(mode)
    pinned: list[str] = []
    if mode in (ACCIVELLE, ACCIVELLE_SIGN_IN):
        try:
            found = socket.getaddrinfo(ACCIVELLE_HOST, 443, type=socket.SOCK_STREAM)
        except OSError:
            found = []
        found.sort(key=lambda a: a[0] != socket.AF_INET)  # IPv4 first
        pinned = list(dict.fromkeys(a[4][0] for a in found))
    sys.addaudithook(make_hook(mode, allowed_executables, pinned))
    _installed = True
    return pinned
