"""
copilot/logger.py — Structured JSONL action logger for Bujji Code Copilot.

Logs all actions (analysis, fix, rollback, check) to:
  %LOCALAPPDATA%\\Bujji\\copilot_actions.log
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("bujji.copilot.logger")


def _get_log_path() -> Path:
    local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    log_dir = Path(local_app) / "Bujji"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "copilot_actions.log"


def log_action(
    action: str,
    file_path: str = "",
    outcome: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    """
    Append an entry to the JSONL log file.
    """
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "file": file_path,
        "outcome": outcome,
        **(details or {}),
    }

    try:
        log_path = _get_log_path()
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as exc:
        logger.warning("[CopilotLogger] Failed to write log entry: %s", exc)
