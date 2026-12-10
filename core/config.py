"""Configuration loading: shipped defaults deep-merged with the user's overrides.

Defaults live in ``config/default.json``; user overrides in
``%APPDATA%/LiveSubtitleOverlay/config.json`` (Windows) or
``~/Library/Application Support/LiveSubtitleOverlay/config.json`` (macOS).
API keys never go here — they live in the OS keychain (see ``core.secrets``).
"""

from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

# In the packaged app (PyInstaller) bundled data lives under sys._MEIPASS.
REPO_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "default.json"
APP_DIR_NAME = "LiveSubtitleOverlay"


def default_user_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / APP_DIR_NAME


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


class Config:
    """Merged config plus write-back of user overrides (e.g. saved profiles)."""

    def __init__(self, user_dir: Path | None = None, defaults_path: Path = DEFAULT_CONFIG_PATH):
        self.user_dir = Path(user_dir) if user_dir else default_user_dir()
        self.user_path = self.user_dir / "config.json"
        self._defaults = _read_json(defaults_path)
        self._user = _read_json(self.user_path)
        self._lock = threading.Lock()
        self.data = deep_merge(self._defaults, self._user)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set_user(self, dotted: str, value: Any) -> None:
        """Persist a value into the user override file and the merged view."""
        with self._lock:
            parts = dotted.split(".")
            node = self._user
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = copy.deepcopy(value)
            self.user_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.user_path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(self._user, f, ensure_ascii=False, indent=2)
            tmp.replace(self.user_path)
            self.data = deep_merge(self._defaults, self._user)

    @property
    def data_dir(self) -> Path:
        return self.user_dir / "data"
