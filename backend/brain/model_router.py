"""
brain/model_router.py -- Dynamic Model Routing for Bujji SI Core.

Selects the optimal model/execution pathway based on:
- Task complexity (low-latency fast path vs deep reasoning)
- Privacy & offline preference (local Ollama vs cloud Gemini)
- Hardware capabilities (CPU vs GPU)
- Task type (computer control, coding, vision, conversation)
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional

from brain.task_state import TaskState, TaskType

logger = logging.getLogger("bujji.brain.router")


class ModelTier(str, Enum):
    FAST_LOCAL = "fast_local"          # Sub-100ms or small local LLM (qwen2.5:3b / 7b)
    REASONING = "reasoning"            # Strong reasoning (gemini-3.8-flash, deepseek-r1, qwen2.5:14b)
    CODING = "coding"                  # Code analysis & generation (qwen2.5-coder, deepseek-coder)
    VISION = "vision"                  # Vision & screenshot analysis (llava, qwen2-vl, gemini-flash-vision)
    AGENT_TOOL = "agent_tool"          # Direct execution by computer agent or tool layer


@dataclass
class RouteDecision:
    tier: ModelTier
    provider: str                      # "ollama", "gemini", "agent", "tool"
    model_name: str
    bypass_llm: bool = False           # True if handled directly by deterministic tools
    estimated_latency_ms: int = 10
    rationale: str = ""


class ModelRouter:
    """Routes incoming tasks to the best execution tier."""

    def __init__(self):
        self.default_provider = os.environ.get("LLM_PROVIDER", "gemini")
        self.fast_model = os.environ.get("OLLAMA_FAST_MODEL", "qwen2.5:7b")
        self.reasoning_model = os.environ.get("LLM_MODEL", "gemini-3.8-flash")
        self.vision_model = os.environ.get("VISION_MODEL", "qwen2-vl:7b")
        self.coder_model = os.environ.get("CODER_MODEL", "qwen2.5-coder:7b")

    def route(self, task: TaskState) -> RouteDecision:
        t_type = task.task_type

        # 1. Deterministic computer / OS actions -> bypass LLM completely (Zero LLM latency!)
        if t_type in (
            TaskType.DIRECT_TOOL,
            TaskType.APP_LAUNCH,
            TaskType.URL_NAVIGATION,
            TaskType.MEDIA_CONTROL,
            TaskType.SYSTEM_ACTION,
        ):
            return RouteDecision(
                tier=ModelTier.AGENT_TOOL,
                provider="agent",
                model_name="none",
                bypass_llm=True,
                estimated_latency_ms=15,
                rationale="Deterministic OS tool, direct execution",
            )

        # 2. Advanced Computer Agent workflows (WhatsApp, ChatGPT, Browser) -> Agent execution
        if t_type in (
            TaskType.WHATSAPP_MESSAGE,
            TaskType.CHATGPT_AUTOMATION,
            TaskType.BROWSER_WORKFLOW,
            TaskType.COMPUTER_ACTION,
        ):
            return RouteDecision(
                tier=ModelTier.AGENT_TOOL,
                provider="computer_agent",
                model_name="none",
                bypass_llm=True,
                estimated_latency_ms=250,
                rationale="Computer Agent workflow with programmatic DOM/API control",
            )

        # 3. Compound multi-step plans -> Planner with reasoning model
        if t_type == TaskType.COMPOUND_PLAN:
            return RouteDecision(
                tier=ModelTier.REASONING,
                provider=self.default_provider,
                model_name=self.reasoning_model,
                bypass_llm=False,
                estimated_latency_ms=600,
                rationale="Multi-step compound plan decomposition",
            )

        # 4. Code analysis
        if t_type == TaskType.CODE_ANALYSIS or any(
            w in task.raw_utterance.lower() for w in ("debug", "code", "function", "traceback", "syntax error")
        ):
            return RouteDecision(
                tier=ModelTier.CODING,
                provider=self.default_provider,
                model_name=self.coder_model if self.default_provider == "ollama" else self.reasoning_model,
                bypass_llm=False,
                estimated_latency_ms=750,
                rationale="Technical code analysis and debugging",
            )

        # 5. General conversational query
        # If utterance is short and simple, use fast path
        if len(task.raw_utterance.split()) <= 6:
            return RouteDecision(
                tier=ModelTier.FAST_LOCAL,
                provider="ollama" if os.environ.get("OLLAMA_ENABLED") == "true" else self.default_provider,
                model_name=self.fast_model if os.environ.get("OLLAMA_ENABLED") == "true" else self.reasoning_model,
                bypass_llm=False,
                estimated_latency_ms=300,
                rationale="Short conversational exchange",
            )

        # 6. Deep reasoning for complex questions
        return RouteDecision(
            tier=ModelTier.REASONING,
            provider=self.default_provider,
            model_name=self.reasoning_model,
            bypass_llm=False,
            estimated_latency_ms=600,
            rationale="Complex conversational reasoning and explanation",
        )


# Global singleton
model_router = ModelRouter()
