"""Picks the adapter for the running OS."""

from __future__ import annotations

import sys
from typing import Callable, Optional

from .base import Adapter, AdapterError


class UnsupportedPlatform(Exception):
    pass


def get_adapter(project_of: Optional[Callable[[str], str]] = None) -> Adapter:
    if sys.platform == "darwin":
        from .macos import MacAdapter

        return MacAdapter(project_of=project_of)
    if sys.platform == "win32":
        from .windows import WindowsAdapter

        return WindowsAdapter()
    raise UnsupportedPlatform(f"DayPaw supports macOS and Windows, not {sys.platform}.")


__all__ = ["get_adapter", "Adapter", "AdapterError", "UnsupportedPlatform"]
