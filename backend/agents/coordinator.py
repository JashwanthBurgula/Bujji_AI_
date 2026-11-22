"""
agents/coordinator.py -- Master Multi-Agent Swarm (MAS) Coordinator.

Directs user queries to the optimal specialized agent:
- CompanionAgent (Empathy, anticipatory dialogue, hunger, boredom, personalized care)
- WebSearchAgent (Live web search, today's current affairs, news briefing)
- LaptopControlAgent (Complete keyboard, cursor, mouse, typing, and window automation)
- LifestyleBookingAgent (BookMyShow movie booking, Swiggy/Zomato food ordering)
- CodeForgeAgent (Autonomous coding, virtualenv setup, bug fixing, test running)
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from agents.base import AgentResult, BaseAgent
from agents.companion_agent import CompanionAgent
from agents.web_search_agent import WebSearchAgent
from agents.laptop_control_agent import LaptopControlAgent
from agents.lifestyle_booking_agent import LifestyleBookingAgent
from agents.codeforge_agent import CodeForgeAgent

logger = logging.getLogger("bujji.agents.coordinator")


class AgentCoordinator:
    """Master orchestrator for Bujji's multi-agent swarm."""

    def __init__(self):
        self.companion = CompanionAgent()
        self.web_search = WebSearchAgent()
        self.laptop_control = LaptopControlAgent()
        self.lifestyle_booking = LifestyleBookingAgent()
        self.codeforge = CodeForgeAgent()

        self.agents: List[BaseAgent] = [
            self.companion,
            self.web_search,
            self.laptop_control,
            self.lifestyle_booking,
            self.codeforge,
        ]

    def route_and_execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> Optional[AgentResult]:
        """
        Evaluate utterance across all agents.
        Returns AgentResult from the winning agent if confidence >= 0.75, else None.
        """
        raw = utterance.strip()
        if not raw:
            return None

        candidates: List[Tuple[float, int, BaseAgent]] = []
        for agent in self.agents:
            conf = agent.can_handle(raw, context)
            if conf >= 0.70:
                # tuple of (confidence, priority, agent)
                candidates.append((conf, agent.priority, agent))

        if not candidates:
            return None

        # Sort by confidence descending, then by priority descending
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        best_conf, best_prio, best_agent = candidates[0]
        logger.info(
            "[AgentCoordinator] Selected agent=%s (conf=%.2f, prio=%d) for utterance: %r",
            best_agent.name, best_conf, best_prio, raw,
        )

        try:
            return best_agent.execute(raw, context)
        except Exception as e:
            logger.error("[AgentCoordinator] Agent %s failed: %s", best_agent.name, e, exc_info=True)
            return AgentResult(
                agent_name=best_agent.name,
                success=False,
                spoken_reply=f"Sir, I ran into an error while handling that with the {best_agent.name} agent: {e}",
                error=str(e),
            )


# Global singleton
agent_coordinator = AgentCoordinator()
