"""
memory/working_memory.py -- Active Working Memory for current execution context.

Maintains:
- Active task and goal hierarchy
- Current focused application / contact
- Multi-turn conversation state for the active session
- Volatile scratchpad for compound plans
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("bujji.memory.working")


@dataclass
class WorkingMemory:
    active_user: str = "Jashwanth"
    current_task_id: Optional[str] = None
    last_action: Optional[str] = None
    last_recipient: Optional[str] = None
    last_app: Optional[str] = None
    scratchpad: Dict[str, Any] = field(default_factory=dict)
    active_goals: List[str] = field(default_factory=list)
    recent_entities: Dict[str, Any] = field(default_factory=dict)

    def set_active_task(self, task_id: str, goal: str) -> None:
        self.current_task_id = task_id
        self.active_goals.append(goal)
        logger.debug("[WorkingMemory] Set active task: %s (goal: %s)", task_id, goal)

    def complete_task(self, task_id: str) -> None:
        if self.current_task_id == task_id:
            self.current_task_id = None
        if self.active_goals:
            self.active_goals.pop()
        logger.debug("[WorkingMemory] Completed task: %s", task_id)

    def update_context(self, app: Optional[str] = None, recipient: Optional[str] = None) -> None:
        if app:
            self.last_app = app
        if recipient:
            self.last_recipient = recipient


# Global singleton
working_memory = WorkingMemory()
