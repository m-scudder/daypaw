"""Removes what a window title should never give away.

Runs twice: before a reading is saved, and again when a day is reported, so
titles recorded before a rule existed are covered too.
"""

from __future__ import annotations

import re

from . import web

PRIVATE_TITLE = "Private window"
HIDDEN = "[hidden]"

# How browsers mark a private window in its title. The browser is also asked
# directly (adapters/macos.py), but it doesn't always answer in time.
_PRIVATE = re.compile(
    r"\(incognito\)\s*$|\bBrave \(private\)"               # Chrome, Brave
    r"|\(incognito\) [-–—] [^-–—]+$"                       # Chrome with a profile name
    r"|[-–—\[] ?InPrivate\]?(?: [-–—] .*)?$"                # Edge
    r"|[-–—(] ?(?:Mozilla Firefox )?Private Browsing\)?$"  # Firefox, Safari
    , re.I)

_TERMINALS = re.compile(r"terminal|iterm|warp|ghostty|kitty|alacritty|wezterm|hyper|tabby|powershell|pwsh|^cmd", re.I)

# macOS Terminal can show a command's whole environment: "npm TERM=xterm PATH=/usr/bin".
_SETTING = r"(?<![\w-])[A-Za-z_][A-Za-z0-9_]*\\?="
_SETTINGS = re.compile(rf"\s*{_SETTING}.*?(?=\s[—–]\s|$)", re.S)
_ENVIRONMENT = re.compile(r"\s*(?<![\w-])[A-Z_][A-Z0-9_]+\\?=\S*\s+[A-Z_][A-Z0-9_]+\\?=.*?(?=\s[—–]\s|$)", re.S)

_SECRETS = [
    # --token abc, --api-key=abc, password: abc
    (re.compile(r"(--?(?:[\w-]*(?:password|passwd|token|secret|api-?key|access-?key))[= ]\s*)(\"[^\"]*\"|'[^']*'|\S+)", re.I),
     rf"\1{HIDDEN}"),
    (re.compile(r"(\b(?:bearer|basic) )[\w.~+/=-]{8,}", re.I), rf"\1{HIDDEN}"),
    (re.compile(r"(\s-u\s+[^\s:]+:)\S+"), rf"\1{HIDDEN}"),  # curl -u user:password
    (re.compile(r"(://[^/\s:@]*:)[^/\s@]+(?=@)"), rf"\1{HIDDEN}"),  # https://user:password@host
    (re.compile(r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{10,}"
                r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)"), HIDDEN),
]


def is_private(app: str, title: str) -> bool:
    return web.is_browser(app) and bool(_PRIVATE.search((title or "").strip()))


def clean(app: str, title: str, url: str = "") -> tuple[str, str]:
    """(title, url) that are safe to keep."""
    if not title:
        return title, url
    if is_private(app, title):
        return PRIVATE_TITLE, ""
    title = (_SETTINGS if _TERMINALS.search(app or "") else _ENVIRONMENT).sub("", title)
    for pattern, safe in _SECRETS:
        title = pattern.sub(safe, title)
    return title.strip(), url
