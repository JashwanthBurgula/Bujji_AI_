"""
agents/companion_agent.py -- Conversational, Empathy & Anticipatory AI Companion.

Specializes in:
1. Deep conversational understanding with personal assistant persona ("Sir").
2. Proactive anticipation and IMMEDIATE multi-task execution of user needs:
   - "I am hungry" / "starving" -> Opens Swiggy with Biryani immediately and asks if Zomato is preferred!
   - "I want to travel to Udaipur" -> Opens MakeMyTrip & Google Flights immediately and asks about dates/hotels!
   - "I am bored" / "feeling bored" -> Opens BookMyShow immediately to show top trending movies in theaters!
   - "I'm tired" -> Offers relaxation, music, and dimming display.
3. Multi-turn dialogue follow-ups without stalling.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from agents.base import AgentResult, BaseAgent

logger = logging.getLogger("bujji.agents.companion")

# Intent regex patterns
_HUNGER_RE = re.compile(
    r"\b(?:i(?:'m|\s+am|\s*am)?\s+(?:hungry|starving|famished)|hunger|want\s+(?:to\s+eat|food)|need\s+food)\b",
    re.IGNORECASE,
)

_BOREDOM_RE = re.compile(
    r"\b(?:i(?:'m|\s+am|\s*am)?\s+(?:bored|boared|boring)|feeling\s+bored|nothing\s+to\s+do|entertain\s+me)\b",
    re.IGNORECASE,
)

_TIRED_RE = re.compile(
    r"\b(?:i(?:'m|\s+am|\s*am)?\s+(?:tired|sleepy|exhausted)|need\s+(?:rest|sleep))\b",
    re.IGNORECASE,
)

_TRAVEL_RE = re.compile(
    r"\b(?:travel|travell|trip|visit|go\s+to|going\s+to|fly\s+to|vacation|holiday|tour)\s+(?:to\s+)?(?P<destination>[a-zA-Z\s]+)",
    re.IGNORECASE,
)

_AFFIRMATION_RE = re.compile(
    r"^(?:yes|yeah|yep|sure|please|ok|okay|do\s+it|order(?:\s+it)?|book(?:\s+it)?|open\s+it|go\s+ahead|why\s+not)(?:[\s,!.?]|$)",
    re.IGNORECASE,
)


class CompanionAgent(BaseAgent):
    """Conversational companion that understands personal needs and anticipates actions."""

    def __init__(self):
        super().__init__(name="companion", role="Personal Empathy & Anticipatory Companion", priority=40)
        self.pending_offer: Optional[str] = None

    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        raw = utterance.strip().lower()

        # 1. Pending offer affirmation
        if self.pending_offer and _AFFIRMATION_RE.search(raw):
            return 0.98

        # 2. Travel triggers
        if _TRAVEL_RE.search(raw):
            return 0.97

        # 3. Hunger triggers
        if _HUNGER_RE.search(raw):
            return 0.96

        # 4. Boredom triggers
        if _BOREDOM_RE.search(raw):
            return 0.95

        # 5. Tiredness triggers
        if _TIRED_RE.search(raw):
            return 0.90

        return 0.0

    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        raw = utterance.strip().lower()
        logger.info("[CompanionAgent] Handling utterance: %r [pending_offer=%s]", raw, self.pending_offer)

        # ── Branch A: Travel Request -> Immediate MakeMyTrip & Flights ────────
        m_travel = _TRAVEL_RE.search(raw)
        if m_travel:
            dest = m_travel.group("destination").strip()
            dest = re.sub(r"\b(?:cheap|best|flight|ticket|tickets|with|for)\b", "", dest, flags=re.I).strip()
            dest = dest.title() or "Udaipur"
            from agents.lifestyle_booking_agent import LifestyleBookingAgent
            lifestyle = LifestyleBookingAgent()
            res = lifestyle.book_travel(destination=dest)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=(
                    f"Sir, {dest} is a wonderful destination! I have opened MakeMyTrip and Google Flights right now to search for the best and cheapest flights for you. "
                    f"When would you like to travel, how many days will you stay, and shall I look up the best heritage hotels as well?"
                ),
                actions_taken=res.actions_taken,
                data=res.data,
            )

        # ── Branch B: Hunger Trigger -> Immediate Swiggy Biryani Launch ──────
        if _HUNGER_RE.search(raw):
            self.pending_offer = "food_biryani"
            from agents.lifestyle_booking_agent import LifestyleBookingAgent
            lifestyle = LifestyleBookingAgent()
            res = lifestyle.order_food(query="Biryani", platform="swiggy")
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Sir, I have opened Swiggy with the best Biryani from top nearby restaurants for you right away! Should I also open Zomato or help you pick a specific restaurant?",
                actions_taken=res.actions_taken,
                data=res.data,
                proactive_suggestion="Opened Swiggy Biryani; ready to open Zomato or order",
            )

        # ── Branch C: Boredom Trigger -> Immediate BookMyShow Movies Launch ────
        if _BOREDOM_RE.search(raw):
            self.pending_offer = "movie_bookmyshow"
            from agents.lifestyle_booking_agent import LifestyleBookingAgent
            lifestyle = LifestyleBookingAgent()
            res = lifestyle.book_movie(city="hyderabad")
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Sir, I have opened BookMyShow with today's top trending movies in nearby theaters. Tell me which one you'd like to watch, and I'll help you pick the best seat!",
                actions_taken=res.actions_taken,
                data=res.data,
                proactive_suggestion="Opened BookMyShow; ready to pick best seat",
            )

        # ── Branch D: Pending Offer Affirmations ──────────────────────────────
        if self.pending_offer and _AFFIRMATION_RE.search(raw):
            offer = self.pending_offer
            self.pending_offer = None

            if offer == "food_biryani":
                from agents.lifestyle_booking_agent import LifestyleBookingAgent
                lifestyle = LifestyleBookingAgent()
                res = lifestyle.order_food(query="Biryani", platform="zomato")
                return AgentResult(
                    agent_name=self.name,
                    success=True,
                    spoken_reply="Opening Zomato as well, Sir! You can compare the delivery time and best offers.",
                    actions_taken=res.actions_taken,
                    data=res.data,
                )

            elif offer == "movie_bookmyshow":
                from agents.lifestyle_booking_agent import LifestyleBookingAgent
                lifestyle = LifestyleBookingAgent()
                res = lifestyle.book_movie(city="hyderabad")
                return AgentResult(
                    agent_name=self.name,
                    success=True,
                    spoken_reply="Certainly, Sir! BookMyShow is ready. Let's reserve the best seats for you.",
                    actions_taken=res.actions_taken,
                    data=res.data,
                )

        # ── Branch E: Tiredness Trigger ────────────────────────────────────────
        if _TIRED_RE.search(raw):
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Sir, you've worked hard today. Would you like me to play some relaxing music or dim your display brightness?",
                proactive_suggestion="Play relaxing music and reduce brightness",
            )

        # Default fallback
        return AgentResult(
            agent_name=self.name,
            success=True,
            spoken_reply="I am here for you, Sir. How may I assist you right now?",
        )
