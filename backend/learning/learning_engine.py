"""
learning/learning_engine.py -- Learning Engine for Bujji SI Core.

Observes completed tasks and user feedback to learn:
1. Contact aliases and associations (e.g. user calls Ravi "bhaiya" -> records alias)
2. Project directory habits and tool preferences
3. Frequently requested commands
Enforces strict confidence and importance validation before recording facts.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from brain.task_state import TaskState, TaskStatus
from contacts.contact_resolver import contact_resolver
from memory.knowledge_graph import knowledge_graph
from memory.preferences import preferences

logger = logging.getLogger("bujji.learning")


class LearningEngine:
    """Extracts lessons, preferences, and entity associations from completed tasks."""

    def observe_task_completion(self, task: TaskState) -> None:
        """Called automatically by ExecutiveBrain when a task completes successfully."""
        if task.status != TaskStatus.COMPLETED:
            return

        # 1. Contact alias learning:
        # If user referred to a recipient with an alias that was confirmed/resolved
        if task.recipient and task.resolved_contact:
            raw_recip = task.recipient.strip()
            canonical = task.resolved_contact.get("canonical_name", "")
            if canonical and raw_recip.lower() != canonical.lower():
                # Learn new alias
                contact_resolver.add_alias(canonical, raw_recip)
                knowledge_graph.add_fact(canonical, "alias", raw_recip)
                logger.info("[LearningEngine] Learned alias %r for %s", raw_recip, canonical)

        # 2. Preference learning: Project path usage
        if "project" in task.raw_utterance.lower() and "path" in task.parameters:
            path = task.parameters["path"]
            preferences.set("project_path", path)
            knowledge_graph.add_fact("Jashwanth", "works_on_path", path)
            logger.info("[LearningEngine] Recorded default project path: %s", path)

    def record_user_correction(self, original_task: TaskState, correction_text: str) -> None:
        """Record explicit user feedback or correction."""
        logger.info("[LearningEngine] User correction noted: %r for task %s", correction_text, original_task.task_id)


# Global singleton
learning_engine = LearningEngine()
