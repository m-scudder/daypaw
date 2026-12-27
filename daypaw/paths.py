"""Where DayPaw keeps its files. Override with --data-dir or DAYPAW_DATA_DIR."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

APP_NAME = "DayPaw"


def default_data_dir() -> Path:
    env = os.environ.get("DAYPAW_DATA_DIR")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "daypaw"


class Paths:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else default_data_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "daypaw.db"
        self.config = self.root / "config.json"
        self.pause = self.root / "pause"
        self.lock = self.root / "recorder.lock"
        self.log = self.root / "daypaw.log"
        self.status = self.root / "status.json"
        self.accivelle = self.root / "accivelle.json"
        self.notes = self.root / "notes.json"  # can the background job write the notes?
        self.menu_off = self.root / "menu-off"  # there when the menu bar cat is hidden
        self.wanted = self.root / "open.txt"  # what the menu bar cat asked to see
        self.sync_lock = self.root / "accivelle.lock"
