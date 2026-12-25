"""
backend/version_info.py -- Runtime startup version banner (logs + Orb overlay).

Reports git short commit hash, CONTINUOUS_MODE, STT model, and active TTS engine/mother-voice
mode with zero secrets or sensitive paths so stale running processes are immediately visible.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict

_REPO_ROOT = Path(__file__).resolve().parent.parent


class RuntimeVersionBanner(BaseModel):
    """Structured startup version metadata sent to logs and the Orb overlay."""

    model_config = ConfigDict(frozen=True)

    commit: str
    continuous_mode: bool
    stt_model: str
    tts_en: str
    tts_active: str

    @property
    def short_label(self) -> str:
        mode = "cont" if self.continuous_mode else "wake"
        return f"{self.commit} · {mode} · {self.stt_model}"

    @property
    def log_line(self) -> str:
        return (
            f"[BUJJI VERSION] commit={self.commit} "
            f"continuous={str(self.continuous_mode).lower()} "
            f"stt={self.stt_model} "
            f"tts_en={self.tts_en} "
            f"tts_active={self.tts_active}"
        )


def get_git_short_commit(repo_root: Optional[Path] = None) -> str:
    """Return short git HEAD hash, or 'unknown' if git is unavailable."""
    root = repo_root or _REPO_ROOT
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
        commit = out.strip()
        return commit or "unknown"
    except Exception:
        return "unknown"


def build_version_banner(
    *,
    continuous_mode: bool,
    stt_model: str,
    tts_routing_en: str = "",
    mother_voice_enabled: Optional[bool] = None,
    commit: Optional[str] = None,
) -> RuntimeVersionBanner:
    """Assemble the safe runtime version banner with zero secrets or file paths."""
    short_commit = commit or get_git_short_commit()
    tts_en = (os.environ.get("BUJJI_TTS_EN", "edge").strip().lower() or "edge")
    if mother_voice_enabled is None:
        mother_voice_enabled = os.environ.get("BUJJI_MOTHER_VOICE_ENABLED", "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if mother_voice_enabled:
        fallback = os.environ.get("BUJJI_ENGLISH_TTS_FALLBACK", "edge_tts").strip().lower() or "edge_tts"
        tts_active = f"mother_voice+{fallback}"
    else:
        tts_active = tts_routing_en or ("xtts" if tts_en == "xtts" else "edge_tts")

    return RuntimeVersionBanner(
        commit=short_commit,
        continuous_mode=bool(continuous_mode),
        stt_model=(stt_model or "unknown").strip(),
        tts_en=tts_en,
        tts_active=tts_active,
    )
