"""
agents/base.py -- Foundation interfaces for Bujji's Multi-Agent Swarm (MAS).

Every specialized agent extends BaseAgent and defines:
- name: Unique identifier for the agent
- role: Human-readable role description
- priority: Integer routing priority (higher executes first)
- can_handle(utterance, context) -> float confidence (0.0 to 1.0)
- execute(utterance, context) -> AgentResult
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("bujji.agents.base")


@dataclass
class AgentResult:
    """Result returned by a specialized agent upon execution."""
    agent_name: str
    success: bool
    spoken_reply: str
    actions_taken: List[str] = field(default_factory=list)
    proactive_suggestion: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)
    requires_follow_up: bool = False
    follow_up_prompt: Optional[str] = None
    error: Optional[str] = None


class BaseAgent(ABC):
    """Abstract base class for all specialized Bujji agents."""

    def __init__(self, name: str, role: str, priority: int = 10):
        self.name = name
        self.role = role
        self.priority = priority

    @abstractmethod
    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        """
        Evaluate whether this agent should handle the user utterance.
        Returns a confidence score between 0.0 (cannot handle) and 1.0 (exact match).
        """
        pass

    @abstractmethod
    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        """Execute the task and return structured AgentResult."""
        pass
