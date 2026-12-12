"""
config.py - Hope's small settings file.

Settings live in a JSON file in your user folder:
  Windows:  C:\\Users\\<you>\\.hope\\settings.json
  macOS/Linux: ~/.hope/settings.json

The API key is stored there in plain text, readable by your user account
only. If you'd rather not store it at all, set the ANTHROPIC_API_KEY
environment variable instead; Hope uses that first.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

CONFIG_DIR = Path.home() / ".hope"
CONFIG_FILE = CONFIG_DIR / "settings.json"

DEFAULTS = {
    "api_key": "",
    "speed": 1.0,
    "font_size": 12,
}


def load_settings(path: Path = CONFIG_FILE) -> dict:
    settings = dict(DEFAULTS)
    try:
        settings.update(json.loads(path.read_text(encoding="utf-8")))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass  # first run or broken file: fall back to defaults
    return settings


def save_settings(settings: dict, path: Path = CONFIG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # owner-only on macOS/Linux; harmless on Windows
    except OSError:
        pass


def resolve_api_key(settings: dict) -> str | None:
    """Environment variable wins over the saved key."""
    return os.environ.get("ANTHROPIC_API_KEY") or settings.get("api_key") or None
