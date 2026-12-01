"""Platform choices shared by the engine and its launchers."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def audio_driver() -> str:
    return {"darwin": "coreaudio", "win32": "dsound"}.get(sys.platform, "pulseaudio")


def device_setting() -> str:
    return f"audio.{audio_driver()}.device"


def settings_path() -> Path:
    if override := os.environ.get("KEYPIANO_CONF"):
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "KeyPiano/settings.json"


def automatic_updates() -> bool:
    return sys.platform in ("darwin", "win32") and getattr(sys, "frozen", False)
