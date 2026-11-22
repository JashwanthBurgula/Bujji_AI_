"""
backend/core/agent_interface.py -- AgentInterface Abstract Base Class and TaskResult.

Standardized contract for Bujji agents across cognitive, desktop, and communication domains:
- name, description
- can_handle(intent) -> bool
- execute(task_state, context) -> TaskResult
- verify(task_state, result) -> bool
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from brain.task_state import TaskState


@dataclass
class TaskResult:
    """Outcome of an agent execution."""
    success: bool
    output: Any = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class AgentInterface(ABC):
    """
    Standard interface for all autonomous and domain-specific agents in Bujji.
    """

    def __init__(self, name: str, description: str = "") -> None:
        self.name = name
        self.description = description

    @abstractmethod
    def can_handle(self, intent: str | Any) -> bool:
        """Determines whether this agent can execute the specified intent."""
        raise NotImplementedError

    @abstractmethod
    def execute(
        self,
        task_state: TaskState,
        context: Optional[Dict[str, Any]] = None,
    ) -> TaskResult:
        """Executes the task and returns a structured TaskResult."""
        raise NotImplementedError

    def verify(self, task_state: TaskState, result: TaskResult) -> bool:
        """
        Verifies that the executed task achieved its intended outcome.
        Default implementation checks `result.success`.
        """
        return result.success and task_state is not None


class EchoTestAgent(AgentInterface):
    """Reference implementation of AgentInterface for testing and verification."""

    def __init__(self) -> None:
        super().__init__(name="echo_test_agent", description="Echoes back the raw utterance and marks success.")

    def can_handle(self, intent: str | Any) -> bool:
        return intent in ("test.echo", "echo")

    def execute(
        self,
        task_state: TaskState,
        context: Optional[Dict[str, Any]] = None,
    ) -> TaskResult:
        output_text = f"Echo: {task_state.raw_utterance}"
        task_state.output_message = output_text
        return TaskResult(success=True, output=output_text, metadata={"context": context or {}})

    def verify(self, task_state: TaskState, result: TaskResult) -> bool:
        return result.success and result.output is not None and len(str(result.output)) > 0
