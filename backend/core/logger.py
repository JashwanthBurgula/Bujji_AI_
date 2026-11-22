"""
backend/core/logger.py -- Contextual Task-ID Logging with Redaction.

Propagates task IDs across async and synchronous code execution via ContextVar,
attaching [task_id=<uuid>] to every log record, backed by the PIIRedactionFilter.
"""
from __future__ import annotations

import logging
import sys
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

from security.redaction import PIIRedactionFilter

_current_task_id: ContextVar[str] = ContextVar("current_task_id", default="system")


def get_current_task_id() -> str:
    """Return the active task ID for the current context."""
    return _current_task_id.get()


def set_current_task_id(task_id: str) -> None:
    """Set the active task ID for the current context."""
    _current_task_id.set(task_id or "system")


class TaskIDFilter(logging.Filter):
    """Injects current task_id into each log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.task_id = get_current_task_id()
        return True


def configure_bujji_logging(log_file: Optional[Path | str] = None, level: int = logging.INFO) -> None:
    """
    Configures root logging with TaskID injection and PII redaction.
    """
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] [task_id=%(task_id)s] %(name)s: %(message)s"
    )

    task_filter = TaskIDFilter()
    redact_filter = PIIRedactionFilter()

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Attach to existing handlers or add standard stdout handler
    if not root_logger.handlers:
        console_handler = logging.StreamHandler(sys.stdout)
        root_logger.addHandler(console_handler)

    for handler in root_logger.handlers:
        handler.setFormatter(formatter)
        handler.addFilter(task_filter)
        handler.addFilter(redact_filter)

    if log_file:
        file_path = Path(log_file)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(str(file_path), encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(task_filter)
        file_handler.addFilter(redact_filter)
        root_logger.addHandler(file_handler)
