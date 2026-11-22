"""
brain/task_state.py -- Unified Structured Task State and Execution Lifecycle for Bujji SI Core.

Single Source of Truth for task state, lifecycle enums, task step execution trace,
privacy-compliant data masking, and SQLite task outcome persistence.
"""
from __future__ import annotations

import logging
import os
import pathlib
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PHONE_PATTERN = re.compile(r'(\+?91[\s\-]?[6-9]\d{9}|\b[6-9]\d{9}\b|\+\d{1,3}[\s\-]?\d{6,14})')
QUOTED_TEXT_PATTERN = re.compile(r'["\'](.*?)["\']')


class TaskStatus(str, Enum):
    PENDING = "pending"
    PLANNING = "planning"
    ROUTED = "routed"
    RUNNING = "running"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    WAITING_CONFIRMATION = "waiting_confirmation"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    WAITING_DISAMBIGUATION = "waiting_disambiguation"


class TaskType(str, Enum):
    # Deterministic fast-path
    DIRECT_TOOL = "direct_tool"
    SYSTEM_ACTION = "system_action"
    APP_LAUNCH = "app_launch"
    URL_NAVIGATION = "url_navigation"
    MEDIA_CONTROL = "media_control"
    
    # Advanced Computer Agent
    COMPUTER_ACTION = "computer_action"
    BROWSER_WORKFLOW = "browser_workflow"
    WHATSAPP_MESSAGE = "whatsapp_message"
    WHATSAPP_CALL = "whatsapp_call"
    CHATGPT_AUTOMATION = "chatgpt_automation"
    
    # Cognitive / Reasoning
    KNOWLEDGE_QUERY = "knowledge_query"
    COMPOUND_PLAN = "compound_plan"
    CODE_ANALYSIS = "code_analysis"
    UNKNOWN = "unknown"


class ErrorCode(str, Enum):
    NONE = "none"
    CONTACT_NOT_FOUND = "CONTACT_NOT_FOUND"
    AMBIGUOUS_CONTACT = "AMBIGUOUS_CONTACT"
    APP_NOT_FOUND = "APP_NOT_FOUND"
    BROWSER_TIMEOUT = "BROWSER_TIMEOUT"
    ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
    ACTION_FAILED = "ACTION_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    PERMISSION_REQUIRED = "PERMISSION_REQUIRED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"


class RiskLevel(str, Enum):
    SAFE = "safe"            # Execute automatically without confirmation
    MODERATE = "moderate"    # Configurable confirmation (e.g. sending messages)
    HIGH_IMPACT = "high"     # Strict confirmation (financial, deleting files)


@dataclass
class TaskStep:
    """A single atomic step within a multi-step task plan."""
    step_id: str = ""
    description: str = ""
    tool_or_action: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    status: Any = TaskStatus.PENDING
    result: Optional[Any] = None
    verification_rule: Optional[str] = None
    verified: bool = False
    error: Optional[str] = None
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    retries_left: int = 2
    
    # Attributes for core task state compatibility
    step_name: str = ""
    action: str = ""
    timestamp: float = field(default_factory=time.time)
    duration_ms: float = 0.0
    details: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.step_name and not self.step_id:
            self.step_id = self.step_name
        if self.step_id and not self.step_name:
            self.step_name = self.step_id
        if self.action and not self.tool_or_action:
            self.tool_or_action = self.action
        if self.tool_or_action and not self.action:
            self.action = self.tool_or_action
        if self.details and not self.parameters:
            self.parameters = dict(self.details)
        if self.parameters and not self.details:
            self.details = dict(self.parameters)
        if not self.started_at:
            self.started_at = self.timestamp

    def complete(self, success: bool = True, details: Optional[Dict[str, Any]] = None) -> None:
        self.completed_at = time.time()
        self.duration_ms = (self.completed_at - (self.started_at or self.timestamp)) * 1000.0
        self.status = "succeeded" if success else "failed"
        if details:
            self.details.update(details)
            self.parameters.update(details)


@dataclass
class TaskState:
    """Full lifecycle state for a user request."""
    raw_utterance: str = ""
    task_id: str = field(default_factory=lambda: f"task_{uuid.uuid4().hex[:8]}")
    language: str = "en"
    task_type: TaskType = TaskType.UNKNOWN
    subtype: Optional[str] = None
    risk_level: RiskLevel = RiskLevel.SAFE
    
    # Intent slots
    intent: str = "unknown"
    action: Optional[str] = None
    target: Optional[str] = None
    recipient: Optional[str] = None
    resolved_contact: Optional[Dict[str, Any]] = None
    channel: Optional[str] = None
    message: Optional[str] = None
    parameters: Dict[str, Any] = field(default_factory=dict)
    
    # Execution & Planning
    status: TaskStatus = TaskStatus.PENDING
    steps: List[TaskStep] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)
    verification_result: Optional[str] = None
    user_correction: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    current_step_index: int = 0
    requires_confirmation: bool = False
    confirmation_question: Optional[str] = None
    verification_required: bool = False
    
    # Results & Observation
    output_message: Optional[str] = None
    error_code: ErrorCode = ErrorCode.NONE
    error_detail: Optional[str] = None
    
    # Timing & Observability
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    timings: Dict[str, float] = field(default_factory=dict)
    logs: List[str] = field(default_factory=list)

    def log(self, message: str) -> None:
        elapsed = time.time() - self.created_at
        entry = f"[{elapsed:.3f}s] {message}"
        self.logs.append(entry)

    def add_step(
        self,
        step_name: str,
        action: str = "",
        details: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> TaskStep:
        step = TaskStep(
            step_name=step_name,
            action=action or step_name,
            step_id=step_name,
            description=step_name,
            tool_or_action=action or step_name,
            details=details or {},
            parameters=details or {},
            started_at=time.time(),
            timestamp=time.time(),
            **kwargs,
        )
        self.steps.append(step)
        return step

    def record_error(self, code: str, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        self.errors.append({
            "code": code,
            "message": message,
            "timestamp": time.time(),
            "details": details or {},
        })
        self.error_detail = message

    def transition_to(self, new_status: TaskStatus) -> None:
        logger.debug("Task %s transition: %s -> %s", self.task_id, self.status, new_status)
        self.status = new_status

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "raw_utterance": self.raw_utterance,
            "task_type": self.task_type.value if hasattr(self.task_type, "value") else str(self.task_type),
            "status": self.status.value if hasattr(self.status, "value") else str(self.status),
            "action": self.action,
            "recipient": self.recipient,
            "channel": self.channel,
            "message": self.message,
            "output_message": self.output_message,
            "error_code": self.error_code.value if hasattr(self.error_code, "value") else str(self.error_code),
            "step_count": len(self.steps),
            "current_step": self.current_step_index,
        }


def sanitize_for_storage(text: str) -> str:
    """
    Mask phone numbers and full message bodies to enforce privacy rules:
    - Phone numbers: all but last 2 digits masked ('+91 ******10')
    - Quoted message bodies replaced with '[message]'
    """
    if not text:
        return ""

    def mask_phone(match: re.Match) -> str:
        s = match.group(0)
        digits = re.sub(r'\D', '', s)
        if len(digits) >= 2:
            return f"+91 ******{digits[-2:]}"
        return "******"

    sanitized = PHONE_PATTERN.sub(mask_phone, text)

    # Replace quoted message content (e.g., message 'Hello World' -> message '[message]')
    sanitized = QUOTED_TEXT_PATTERN.sub("'[message]'", sanitized)
    return sanitized


class TaskOutcomeStore:
    """Append-only SQLite store for task execution outcomes."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        if db_path is None:
            backend_dir = Path(__file__).resolve().parent.parent
            db_dir = backend_dir / "data"
            db_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = db_dir / "task_outcomes.db"
        else:
            self.db_path = Path(db_path)

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        conn = self._get_connection()
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS task_outcomes (
                        task_id TEXT PRIMARY KEY,
                        raw_utterance TEXT NOT NULL,
                        intent TEXT NOT NULL,
                        status TEXT NOT NULL,
                        verification_result TEXT,
                        error_code TEXT,
                        execution_duration_ms INTEGER,
                        user_correction TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_task_outcomes_status ON task_outcomes(status);
                """)
        finally:
            conn.close()

    def record_outcome(self, task: TaskState, execution_duration_ms: Optional[int] = None) -> None:
        """
        Record a completed task outcome into SQLite.
        Guarantees that raw telephone numbers and quoted message bodies are masked.
        """
        sanitized_utterance = sanitize_for_storage(task.raw_utterance)
        error_code = task.errors[-1]["code"] if task.errors else None

        if execution_duration_ms is None:
            execution_duration_ms = int((time.time() - task.created_at) * 1000.0)

        conn = self._get_connection()
        try:
            with conn:
                conn.execute("""
                    INSERT OR REPLACE INTO task_outcomes (
                        task_id, raw_utterance, intent, status,
                        verification_result, error_code,
                        execution_duration_ms, user_correction
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    task.task_id,
                    sanitized_utterance,
                    getattr(task, "intent", getattr(task, "action", "unknown")) or "unknown",
                    task.status.value if hasattr(task.status, "value") else str(task.status),
                    task.verification_result,
                    error_code,
                    int(execution_duration_ms),
                    task.user_correction,
                ))
        finally:
            conn.close()

    def get_outcome(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a task outcome by task_id."""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT task_id, raw_utterance, intent, status,
                       verification_result, error_code,
                       execution_duration_ms, user_correction, created_at
                FROM task_outcomes WHERE task_id = ?;
            """, (task_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "task_id": row[0],
                "raw_utterance": row[1],
                "intent": row[2],
                "status": row[3],
                "verification_result": row[4],
                "error_code": row[5],
                "execution_duration_ms": row[6],
                "user_correction": row[7],
                "created_at": row[8],
            }
        finally:
            conn.close()

    def close(self) -> None:
        """Explicit hook for cleanup."""
        pass
