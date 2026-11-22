"""
agents/lifestyle_booking_agent.py -- Entertainment, Travel & Dining Booking Concierge.

Automates:
1. Travel & Flight Booking: MakeMyTrip / Google Flights search for destinations (e.g. Udaipur, Goa, Delhi).
2. BookMyShow movie tickets, trending films, and nearby cinema seat discovery.
3. Swiggy & Zomato food ordering (e.g. hot Biryani from top nearby restaurants).
"""
from __future__ import annotations

import logging
import re
import urllib.parse
import webbrowser
from typing import Any, Dict, Optional

from agents.base import AgentResult, BaseAgent

logger = logging.getLogger("bujji.agents.lifestyle_booking")

_MOVIE_RE = re.compile(
    r"\b(?:book\s+(?:a\s+)?movie|bookmyshow|watch\s+(?:a\s+)?movie|tickets?\s+for|showtimes?|movies?\s+in\s+theaters?)\b",
    re.IGNORECASE,
)

_FOOD_RE = re.compile(
    r"\b(?:order\s+(?:food|biryani|pizza)|swiggy|zomato|get\s+me\s+food|hungry|starving|famished|order\s+lunch|order\s+dinner)\b",
    re.IGNORECASE,
)

_TRAVEL_RE = re.compile(
    r"\b(?:travel|travell|trip|visit|go\s+to|going\s+to|fly\s+to|vacation|holiday|tour|flight\s+ticket|book\s+flight|makemytrip)\b(?:\s+(?:to|for)\s+(?P<destination>[a-zA-Z\s]+))?",
    re.IGNORECASE,
)


class LifestyleBookingAgent(BaseAgent):
    """Automates lifestyle experiences: travel, flights, movies on BookMyShow, dining on Swiggy/Zomato."""

    def __init__(self):
        super().__init__(name="lifestyle_booking", role="Proactive Lifestyle, Travel & Dining Concierge", priority=37)

    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        raw = utterance.strip().lower()
        if _TRAVEL_RE.search(raw):
            return 0.96
        if _MOVIE_RE.search(raw):
            return 0.95
        if _FOOD_RE.search(raw):
            return 0.95
        return 0.0

    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        raw = utterance.strip().lower()

        # 1. Travel & Flight Booking
        m_travel = _TRAVEL_RE.search(raw)
        if m_travel:
            dest = m_travel.group("destination")
            if dest:
                # Clean filler words
                dest = re.sub(r"\b(?:in|on|with|for|at|cheap|best|tickets?|flights?)\b", "", dest, flags=re.I).strip()
            dest = dest or "Udaipur"
            return self.book_travel(destination=dest.title())

        # 2. Movie Booking
        if _MOVIE_RE.search(raw):
            return self.book_movie()

        # 3. Food Delivery
        if _FOOD_RE.search(raw):
            query = "Biryani" if "biryani" in raw or "hungry" in raw else "Food"
            platform = "zomato" if "zomato" in raw else "swiggy"
            return self.order_food(query=query, platform=platform)

        return AgentResult(
            agent_name=self.name,
            success=False,
            spoken_reply="Sir, would you like me to book flights and travel, reserve movie tickets, or order food?",
        )

    def book_travel(self, destination: str = "Udaipur", origin: str = "Hyderabad") -> AgentResult:
        """Launch flight and travel discovery for the destination via MakeMyTrip and Google Flights."""
        clean_dest = destination.strip()
        encoded_dest = urllib.parse.quote(clean_dest)
        
        # MakeMyTrip Flights Search URL
        mmt_url = f"https://www.makemytrip.com/flights/"
        # Google Flights Direct Search URL
        flights_url = f"https://www.google.com/travel/flights?q=flights+from+{urllib.parse.quote(origin)}+to+{encoded_dest}"

        logger.info("[LifestyleBookingAgent] Opening travel discovery: %s", flights_url)
        try:
            webbrowser.open(flights_url)
            webbrowser.open(mmt_url)
        except Exception as e:
            logger.warning("[LifestyleBookingAgent] Browser launch error: %s", e)

        spoken = (
            f"Sir, {clean_dest} is a wonderful choice! I have opened MakeMyTrip and Google Flights to find the cheapest and best flight tickets for you right away. "
            f"When are you planning to fly, and shall I also look up 5-star heritage hotels for your stay?"
        )
        return AgentResult(
            agent_name=self.name,
            success=True,
            spoken_reply=spoken,
            actions_taken=["browser.open_google_flights", "browser.open_makemytrip"],
            data={"destination": clean_dest, "origin": origin, "url": flights_url},
        )

    def book_movie(self, city: str = "hyderabad") -> AgentResult:
        """Launch BookMyShow focused on latest trending movies in the user's city."""
        url = f"https://in.bookmyshow.com/explore/movies-{city.lower()}"
        logger.info("[LifestyleBookingAgent] Opening BookMyShow: %s", url)
        try:
            webbrowser.open(url)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Sir, I have opened BookMyShow with today's top trending movies in your nearby theaters. Tell me which one you'd like to watch, and I'll help you pick the best seat!",
                actions_taken=["browser.open_bookmyshow"],
                data={"url": url, "city": city},
            )
        except Exception as e:
            return AgentResult(
                agent_name=self.name,
                success=False,
                spoken_reply=f"Sir, I couldn't open BookMyShow: {e}",
                error=str(e),
            )

    def order_food(self, query: str = "Biryani", platform: str = "swiggy") -> AgentResult:
        """Launch Swiggy or Zomato search for user's favorite meal immediately."""
        encoded = urllib.parse.quote(query)
        if platform.lower() == "zomato":
            url = f"https://www.zomato.com/search?q={encoded}"
        else:
            url = f"https://www.swiggy.com/restaurants/{encoded}"

        logger.info("[LifestyleBookingAgent] Opening food delivery immediately: %s", url)
        try:
            webbrowser.open(url)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Sir, I have opened {platform.capitalize()} with the best {query} from top nearby restaurants for you right away! Should I also check Zomato or help you select a restaurant?",
                actions_taken=[f"browser.open_{platform}"],
                data={"url": url, "query": query, "platform": platform},
            )
        except Exception as e:
            return AgentResult(
                agent_name=self.name,
                success=False,
                spoken_reply=f"Sir, I couldn't open {platform}: {e}",
                error=str(e),
            )
