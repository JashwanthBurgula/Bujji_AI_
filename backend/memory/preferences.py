"""
memory/preferences.py -- User Preferences and Behavioral Memory.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

import env_setup

logger = logging.getLogger("bujji.memory.preferences")

_DEFAULT_PREFERENCES = {
    "preferred_music_app": "spotify",
    "preferred_browser": "chrome",
    "project_path": r"D:\AI_Bujji\Bujji_AI",
    "whatsapp_channel": "desktop",
    "speech_rate": "normal",
    "confirm_moderate_actions": False,
}


class PreferencesManager:
    """Manages user-specific preferences and execution defaults."""

    def __init__(self, storage_path: Optional[Path] = None):
        self.storage_path = storage_path or (env_setup.DATA_DIR / "preferences.json")
        self._data: Dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self._data = dict(_DEFAULT_PREFERENCES)
            self._save()
            return
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
        except Exception as e:
            logger.error("Failed to load preferences: %s", e)
            self._data = dict(_DEFAULT_PREFERENCES)

    def _save(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2)
        except Exception as e:
            logger.error("Failed to save preferences: %s", e)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self._save()
        logger.info("[Preferences] Set %s = %r", key, value)


# Global singleton
preferences = PreferencesManager()
