"""Fail-closed privacy blocklist checked BEFORE any L0 title recording or capture."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.kernel.perception.blocklist")


class BlocklistConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    blocked_process_names: List[str] = Field(default_factory=list)
    blocked_title_patterns: List[str] = Field(default_factory=list)
    blocked_window_classes: List[str] = Field(default_factory=list)


def default_blocklist_path() -> Path:
    return Path(__file__).resolve().parents[3] / "config" / "blocklist.json"


def load_blocklist(path: Optional[Path | str] = None) -> BlocklistConfig:
    p = Path(path) if path else default_blocklist_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return BlocklistConfig.model_validate(raw)
    except Exception as exc:
        logger.error("[Blocklist] Failed loading %s (%s); keeping conservative defaults.", p, exc)
        return BlocklistConfig(
            blocked_process_names=["1password.exe", "bitwarden.exe", "keepass.exe", "consent.exe"],
            blocked_title_patterns=["password", "passkey", "bank", "incognito", "inprivate", "otp", "2fa"],
            blocked_window_classes=["Credential Dialog Xaml Host"],
        )


class BlocklistChecker:
    """Checks process name, window class, and title patterns before recording or capturing."""

    def __init__(self, config: Optional[BlocklistConfig] = None, path: Optional[Path | str] = None) -> None:
        self.config = config if config is not None else load_blocklist(path)
        self._procs = frozenset(p.strip().lower() for p in self.config.blocked_process_names if p.strip())
        self._titles = tuple(t.strip().lower() for t in self.config.blocked_title_patterns if t.strip())
        self._classes = frozenset(c.strip().lower() for c in self.config.blocked_window_classes if c.strip())

    def check(
        self,
        *,
        process_name: str = "",
        window_title: str = "",
        window_class: str = "",
        is_password_field: bool = False,
    ) -> tuple[bool, str]:
        """Return (is_blocked, reason). Never returns title text inside reason."""
        if is_password_field:
            return True, "password_field"
        proc_l = (process_name or "").strip().lower()
        if proc_l and proc_l in self._procs:
            return True, f"blocked_process:{proc_l}"
        cls_l = (window_class or "").strip().lower()
        if cls_l and cls_l in self._classes:
            return True, "blocked_window_class"
        title_l = (window_title or "").strip().lower()
        if title_l:
            for pat in self._titles:
                if pat in title_l:
                    return True, f"blocked_title_pattern:{pat}"
        return False, ""
