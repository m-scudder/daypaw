"""config.json loading and exclusion matching.

The file is created with safe defaults on first use, so nothing needs to be
configured by hand. It is re-read automatically when it changes.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "excluded_apps": [],
    "excluded_title_keywords": [],
    "summary": {
        "ollama_host": "127.0.0.1",
        "ollama_port": 11434,
        "model": "auto",
        "start_ollama_if_needed": True,
        "include_titles": True,
    },
    "obsidian": {
        "enabled": True,
        "vault": "~/DayPaw Vault",
        "folder": "Daily",
        "summarize": True,
        "lookback_days": 14,
    },
    "git": {
        "enabled": True,
        "roots": ["~"],
        "max_depth": 4,
        "skip_dirs": [],
        "extra_repos": [],
        "author_emails": [],
        "ignore_commit_subjects": [],
    },
    "accivelle": {
        "folder": "DayPaw",
    },
}


class ConfigError(Exception):
    pass


def normalize_app(name: str) -> str:
    """Case-insensitive app key; 'Chrome.exe', 'chrome' and 'Chrome.app' all match."""
    n = (name or "").strip().casefold()
    for suffix in (".exe", ".app"):
        if n.endswith(suffix):
            n = n[: -len(suffix)]
    return n


@dataclass(frozen=True)
class Config:
    excluded_apps: frozenset = frozenset()
    excluded_title_keywords: tuple = ()
    summary: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["summary"]))
    obsidian: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["obsidian"]))
    git: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["git"]))
    accivelle: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["accivelle"]))

    def is_excluded(self, app: str, title: str, url: str = "") -> bool:
        if normalize_app(app) in self.excluded_apps:
            return True
        t = (title or "").casefold() + "\n" + (url or "").casefold()
        return any(k in t for k in self.excluded_title_keywords)


def _string_list(data: dict, key: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f'config.json: "{key}" must be a list of strings')
    return [v for v in value if v.strip()]


def parse_config(data: Any) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("config.json must contain a JSON object")
    apps = frozenset(normalize_app(a) for a in _string_list(data, "excluded_apps"))
    keywords = tuple(k.strip().casefold() for k in _string_list(data, "excluded_title_keywords"))
    summary = dict(DEFAULT_CONFIG["summary"])
    raw_summary = data.get("summary", {})
    if not isinstance(raw_summary, dict):
        raise ConfigError('config.json: "summary" must be an object')
    summary.update(raw_summary)
    obsidian = dict(DEFAULT_CONFIG["obsidian"])
    raw_obsidian = data.get("obsidian", {})
    if not isinstance(raw_obsidian, dict):
        raise ConfigError('config.json: "obsidian" must be an object')
    obsidian.update(raw_obsidian)
    if not isinstance(obsidian.get("vault"), str) or not obsidian["vault"].strip():
        raise ConfigError('config.json: "obsidian.vault" must be a folder path')
    git = dict(DEFAULT_CONFIG["git"])
    raw_git = data.get("git", {})
    if not isinstance(raw_git, dict):
        raise ConfigError('config.json: "git" must be an object')
    git.update(raw_git)
    for key in ("roots", "skip_dirs", "extra_repos", "author_emails", "ignore_commit_subjects"):
        if not isinstance(git.get(key), list) or not all(isinstance(v, str) for v in git[key]):
            raise ConfigError(f'config.json: "git.{key}" must be a list of strings')
    accivelle = dict(DEFAULT_CONFIG["accivelle"])
    raw_accivelle = data.get("accivelle", {})
    if not isinstance(raw_accivelle, dict):
        raise ConfigError('config.json: "accivelle" must be an object')
    accivelle.update(raw_accivelle)
    folder = accivelle.get("folder")
    if not isinstance(folder, str) or not re.fullmatch(r"[^\W_][\w &()-]{0,60}(/[^\W_][\w &()-]{0,60}){0,4}", folder):
        raise ConfigError('config.json: "accivelle.folder" must be a plain folder name, such as "DayPaw"')
    return Config(excluded_apps=apps, excluded_title_keywords=keywords, summary=summary,
                  obsidian=obsidian, git=git, accivelle=accivelle)


def write_default_config(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(DEFAULT_CONFIG, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_config(path: Path, create: bool = True) -> Config:
    path = Path(path)
    if not path.exists():
        if not create:
            return Config()
        write_default_config(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{path} is not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}"
        ) from None
    except OSError as e:
        raise ConfigError(f"Cannot read {path}: {e.strerror}") from None
    return parse_config(data)


class ConfigWatcher:
    """Returns the current Config, reloading when the file changes.

    Raises ConfigError while the file is invalid, so callers can fail safe
    (record nothing) instead of recording with unknown exclusions.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._stamp = None
        self._config: Config | None = None
        self._error: ConfigError | None = None

    def _current_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return None

    def get(self) -> Config:
        stamp = self._current_stamp()
        if stamp is None or stamp != self._stamp or (self._config is None and self._error is None):
            try:
                self._config = load_config(self.path)
                self._error = None
            except ConfigError as e:
                self._config = None
                self._error = e
            self._stamp = self._current_stamp()
        if self._error is not None:
            raise self._error
        return self._config
