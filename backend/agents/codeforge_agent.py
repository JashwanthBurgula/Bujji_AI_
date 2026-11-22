"""
agents/codeforge_agent.py -- Professional Autonomous Coding Agent.

Wraps the CodeForge engine:
1. Translates high-level coding goals into full project architectures.
2. Generates code, tests, and requirements.txt.
3. Automatically sets up isolated virtual environments (.venv) and installs packages.
4. Auto-detects bugs (AST analysis, Windows platform quirks like windows-curses).
5. Self-heals and executes the application in a GUI or terminal window with live feedback.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from agents.base import AgentResult, BaseAgent

logger = logging.getLogger("bujji.agents.codeforge")


class CodeForgeAgent(BaseAgent):
    """Pro developer agent that writes, builds, fixes, and runs software projects."""

    def __init__(self):
        super().__init__(name="codeforge", role="Autonomous Senior Software Engineer", priority=37)

    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        from codeforge.intents import parse_intent, IntentKind
        intent = parse_intent(utterance)
        if intent.kind != IntentKind.UNKNOWN:
            return 0.95
        return 0.0

    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        logger.info("[CodeForgeAgent] Executing code generation/repair: %r", utterance)
        try:
            from codeforge.forge import forge_project
            result = forge_project(utterance)
            return AgentResult(
                agent_name=self.name,
                success=result.success,
                spoken_reply=result.spoken_summary,
                actions_taken=["codeforge.scaffold", "codeforge.venv", "codeforge.run"],
                data={"project_path": str(result.project_path) if result.project_path else None},
            )
        except Exception as e:
            logger.error("[CodeForgeAgent] Forge failed: %s", e, exc_info=True)
            return AgentResult(
                agent_name=self.name,
                success=False,
                spoken_reply=f"Sir, I encountered an issue setting up the project: {e}",
                error=str(e),
            )
