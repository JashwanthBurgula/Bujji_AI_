"""Screen perception contracts (L0–L3 privacy-tiered snapshots, stubbed for K3)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ScreenLevel(str, Enum):
    L0 = "L0"  # Active app, window title, focused control (local, skipped if blocklisted)
    L1 = "L1"  # UIA tree / browser DOM (local)
    L2 = "L2"  # Window screenshot + local OCR (local)
    L3 = "L3"  # Cropped, redacted image -> vision model (cloud, Orb eye shown)


class ScreenSnapshot(BaseModel):
    """Ephemeral per-task snapshot metadata (dropped when task ends)."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    level: ScreenLevel = ScreenLevel.L0
    app_name: str = ""
    window_title: str = ""
    focused_control: str = ""
    blocked: bool = False
    left_device: bool = False
    captured_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    hwnd: Optional[int] = None
