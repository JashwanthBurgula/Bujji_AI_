"""
tools/agent_swarm_tool.py -- Tool wrapper for Bujji Multi-Agent Swarm (MAS).

Directly integrates the specialized agents (CompanionAgent, WebSearchAgent,
LaptopControlAgent, LifestyleBookingAgent, CodeForgeAgent) into the global ToolRouter.
"""
from __future__ import annotations

import logging
from typing import Optional

from agents.coordinator import agent_coordinator

logger = logging.getLogger("bujji.tools.agent_swarm")

AGENT_SWARM_KEYWORDS = [
    # Hunger / Food / Dining
    r"\b(?:hungry|starving|famished|order\s+biryani|order\s+food|swiggy|zomato|order\s+lunch|order\s+dinner)\b",
    # Boredom / Entertainment / Movies
    r"\b(?:bored|boared|boring|book\s+a\s+movie|watch\s+a\s+movie|bookmyshow)\b",
    # Travel / Flights / MakeMyTrip
    r"\b(?:travel|travell|trip|flight|flights|fly\s+to|going\s+to|visit\s+[a-zA-Z]+|vacation|holiday|makemytrip|book\s+a\s+flight)\b",
    # Web search & current affairs & multi-question research
    r"\b(?:current\s+affairs|today'?s\s+news|latest\s+news|news\s+today|headlines|search\s+(?:about|the\s+web|online|google|the\s+internet)|search\s+for\s+(?!all\b|files?\b|pdf\b|documents?\b)\w+|what\s+is\s+the\s+gross|box\s+office|how\s+much\s+(?:did\s+it\s+make|gross)|grossed)\b",
    # Keyboard, typing, cursor & mouse
    r"\b(?:open\s+.+\s+and\s+type|type\s+.+|move\s+(?:the\s+)?cursor|click\s+at|double\s*click|right\s*click|scroll\s+(?:up|down))\b",
    # Affirmation responses to proactive offers
    r"^(?:yes|yeah|sure|please|ok|okay|do\s+it\s*|do\s+that\s*|order\s+it\s*|book\s+it\s*|open\s+it\s*)(?:please)?$",
]


def agent_swarm_handler(user_text: str) -> Optional[str]:
    """Execute query via Multi-Agent Swarm and return spoken reply."""
    result = agent_coordinator.route_and_execute(user_text)
    if result and result.success:
        return result.spoken_reply
    elif result and not result.success:
        return result.spoken_reply
    return None
