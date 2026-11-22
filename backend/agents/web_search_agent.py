"""
agents/web_search_agent.py -- Real-time Web Intelligence & Current Affairs Agent.

Provides Siri- & Gemini-style live web research:
1. Intelligent Query Distillation: Converts conversational multi-clause questions
   ("search about paradise movie and tell me what is the gross it made") into optimal
   search engine keywords ("paradise movie box office gross collection").
2. Real-time news & current affairs via Google News RSS (India + Global).
3. Live HTML web extraction via DuckDuckGo with modern User-Agent headers.
4. Multi-Question LLM Synthesis: Directly answers the user's exact questions
   (e.g., box office gross, scores, facts) in 2 to 3 crisp spoken sentences.
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from agents.base import AgentResult, BaseAgent

logger = logging.getLogger("bujji.agents.web_search")

_CURRENT_AFFAIRS_RE = re.compile(
    r"\b(?:current\s+affairs|today'?s\s+news|latest\s+news|news\s+today|top\s+news|headlines|what\s+is\s+happening\s+today|news\s+updates?)\b",
    re.IGNORECASE,
)

_SEARCH_EXPLICIT_RE = re.compile(
    r"\b(?:search(?:\s+the\s+web|\s+online|\s+google|\s+about|\s+for)?|look\s+up|find\s+out|tell\s+me\s+about|what\s+is\s+the\s+gross|box\s+office|how\s+much\s+(?:did\s+it\s+make|gross))\b",
    re.IGNORECASE,
)


def distill_search_query(raw_text: str) -> str:
    """
    Distills conversational multi-clause queries into focused search engine keywords.
    Example:
      'Bujji search about paradise movie and tell me what is the gross it made'
      -> 'paradise movie box office gross collection'
    """
    text = (raw_text or "").strip()
    # Strip vocatives
    text = re.sub(r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?", "", text, flags=re.I).strip()
    
    # Strip leading search commands
    text = re.sub(r"^(?:search(?:\s+the\s+web|\s+online|\s+google|\s+for|\s+about)?|look\s+up|find\s+out|tell\s+me\s+about)\s+[:\s]*", "", text, flags=re.I).strip()
    
    # Check for compound "and tell me..." clauses
    has_gross = bool(re.search(r"\b(?:gross|box\s+office|collections?|how\s+much\s+(?:money|gross)|made)\b", text, re.I))
    
    # Extract subject before "and tell me" or "and what is"
    subject = re.split(r"\s+(?:and\s+tell\s+me|and\s+what\s+is|and\s+let\s+me\s+know|and\s+find)\s+", text, flags=re.I)[0].strip()
    subject = re.sub(r"^about\s+", "", subject, flags=re.I).strip()
    
    if has_gross and "gross" not in subject.lower() and "box office" not in subject.lower():
        return f"{subject} box office gross collection"
    
    # If no compound split, clean generic noise
    clean = re.sub(r"\b(?:can\s+you|tell\s+me|what\s+is\s+the|what\s+are\s+the|how\s+much|did\s+it\s+make)\b", "", text, flags=re.I).strip()
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean or text


class WebSearchAgent(BaseAgent):
    """Live web search and current affairs research agent."""

    def __init__(self):
        super().__init__(name="web_search", role="Live Web & Current Affairs Intelligence", priority=38)

    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        raw = utterance.strip().lower()
        if _CURRENT_AFFAIRS_RE.search(raw):
            return 0.95
        if _SEARCH_EXPLICIT_RE.search(raw):
            return 0.92
        if any(k in raw for k in ("who is", "who won", "what happened to", "stock price of", "cricket score", "gross it made")):
            return 0.88
        return 0.0

    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        raw = utterance.strip()
        logger.info("[WebSearchAgent] Executing query: %r", raw)

        # 1. Current Affairs & News
        if _CURRENT_AFFAIRS_RE.search(raw):
            return self._handle_current_affairs()

        # 2. General Query Search with Intelligent Distillation
        distilled_query = distill_search_query(raw)
        logger.info("[WebSearchAgent] Distilled query: %r (from %r)", distilled_query, raw)
        return self._handle_general_search(original_prompt=raw, search_query=distilled_query)

    def _handle_current_affairs(self) -> AgentResult:
        """Fetch live headlines from Google News RSS and synthesize an executive briefing."""
        rss_url = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
        headlines: List[str] = []
        try:
            req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                xml_data = resp.read()
                root = ET.fromstring(xml_data)
                items = root.findall(".//item")[:5]
                for item in items:
                    title_elem = item.find("title")
                    if title_elem is not None and title_elem.text:
                        clean_title = re.sub(r"\s*-\s*[^-]+$", "", title_elem.text.strip())
                        headlines.append(clean_title)
        except Exception as e:
            logger.warning("[WebSearchAgent] Google News RSS fetch failed: %s", e)

        if not headlines:
            snippets = self._search_duckduckgo_html("India and world news today")
            if snippets:
                headlines.extend(snippets[:3])

        if not headlines:
            return AgentResult(
                agent_name=self.name,
                success=False,
                spoken_reply="Sir, I checked the live wire, but couldn't retrieve current news updates right now. Please check your internet connection.",
                error="NEWS_FETCH_FAILED",
            )

        briefing = self._synthesize_summary(
            prompt=(
                "Here are the top news headlines fetched live today:\n"
                + "\n".join(f"- {h}" for h in headlines)
                + "\n\nSynthesize this into a crisp, professional 2 to 3 sentence spoken news briefing for your user (address them as 'Sir'). "
                "Highlight the key national and international developments clearly without markdown asterisks."
            ),
            fallback_text=(
                f"Sir, here are today's top headlines: First, {headlines[0]}. "
                f"Second, {headlines[1] if len(headlines) > 1 else ''}. "
                f"And third, {headlines[2] if len(headlines) > 2 else ''}."
            ),
        )

        return AgentResult(
            agent_name=self.name,
            success=True,
            spoken_reply=briefing,
            actions_taken=["web.fetch_google_news_rss"],
            data={"headlines": headlines},
        )

    def _handle_general_search(self, original_prompt: str, search_query: str) -> AgentResult:
        """Perform a web search using live DuckDuckGo HTML extraction and answer the user's specific questions."""
        snippets = self._search_duckduckgo_html(search_query)

        if not snippets:
            # Fallback to Instant Answer API
            instant = self._search_duckduckgo_instant(search_query)
            if instant:
                snippets = [instant]

        if not snippets:
            # Fallback: Open in default browser
            import webbrowser
            encoded = urllib.parse.quote(search_query)
            search_url = f"https://www.google.com/search?q={encoded}"
            try:
                webbrowser.open(search_url)
            except Exception:
                pass
            actions = ["browser.open_google_search"]
            show_req = bool(re.search(r"\b(?:show|display|open|view)\b", original_prompt, re.I))
            if show_req:
                actions.append("browser.show_results")
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Sir, I have searched the web for {search_query!r} and opened the results in your browser.",
                actions_taken=actions,
                data={"query": search_query, "url": search_url},
            )

        # Check if user explicitly asked to see/show the results or if it's a places/restaurants query
        show_requested = bool(re.search(r"\b(?:show\s+(?:it\s+)?(?:to\s+me|me)?|display|open\s+(?:it)?|view|find\s+and\s+show)\b", original_prompt, re.I))
        is_places_query = bool(re.search(r"\b(?:points?|restaurants?|hotels?|places?|cafes?|shops?|stores?|spots?)\b", search_query, re.I))

        actions_taken = ["web.search_duckduckgo_html"]
        if show_requested or is_places_query:
            import webbrowser
            encoded = urllib.parse.quote(search_query)
            if any(k in search_query.lower() for k in ("biryani", "food", "restaurant", "hotel", "point")):
                display_url = f"https://www.google.com/maps/search/{encoded}"
            else:
                display_url = f"https://www.google.com/search?q={encoded}"
            try:
                webbrowser.open(display_url)
                actions_taken.append("browser.show_results")
                logger.info("[WebSearchAgent] Opened browser to display results: %s", display_url)
            except Exception as e:
                logger.debug("Failed opening browser to show results: %s", e)

        # Synthesize snippets via LLM to directly answer the user's multi-questioning
        prompt = (
            f"You are Bujji, an elite personal AI companion speaking to your creator Jashwanth (always address him as 'Sir').\n"
            f"The user asked: {original_prompt}\n\n"
            f"Here are live verified web search results for '{search_query}':\n"
            + "\n".join(f"- {s}" for s in snippets[:4])
            + "\n\nAnswer all parts of the user's question directly, clearly, and conversationally in 2 to 3 spoken sentences. "
            "Mention the top names and ratings found. Note that you have also opened and displayed the results on screen. Do NOT use markdown bolding or asterisks."
        )

        answer = self._synthesize_summary(
            prompt=prompt,
            fallback_text=f"Sir, I have searched and displayed the top results for {search_query} on your screen.",
        )

        return AgentResult(
            agent_name=self.name,
            success=True,
            spoken_reply=answer,
            actions_taken=actions_taken,
            data={"query": search_query, "original_prompt": original_prompt, "snippets": snippets},
        )

    def _search_duckduckgo_html(self, query: str) -> List[str]:
        """Query DuckDuckGo HTML endpoint with modern Chrome headers to extract verified snippets."""
        try:
            url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
            }
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=6) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
                raw_snippets = re.findall(r'<a class="result__snippet[^"]*"[^>]*>(.*?)</a>', html, re.DOTALL)
                clean_snippets: List[str] = []
                for s in raw_snippets:
                    clean = re.sub(r"<[^>]+>", "", s).strip()
                    clean = clean.replace("&#x27;", "'").replace("&quot;", '"').replace("&amp;", "&")
                    if clean and len(clean) > 20:
                        clean_snippets.append(clean)
                return clean_snippets
        except Exception as e:
            logger.debug("[WebSearchAgent] DuckDuckGo HTML extraction error: %s", e)
            return []

    def _search_duckduckgo_instant(self, query: str) -> Optional[str]:
        """Query DuckDuckGo Instant Answer API."""
        try:
            url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(query)}&format=json&no_html=1&skip_disambig=1"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("AbstractText"):
                    return data["AbstractText"]
                if data.get("RelatedTopics"):
                    for t in data["RelatedTopics"]:
                        if isinstance(t, dict) and t.get("Text"):
                            return t["Text"]
        except Exception as e:
            logger.debug("[WebSearchAgent] DuckDuckGo Instant Answer error: %s", e)
        return None

    def _synthesize_summary(self, prompt: str, fallback_text: str) -> str:
        """Call LLM (Gemini or local) to generate a concise spoken summary."""
        try:
            from llm.factory import create_llm
            llm = create_llm()
            ans = llm.generate(prompt)
            if ans and len(ans) > 10:
                # Clean markdown bolding like **text**
                clean_ans = re.sub(r"\*\*(.*?)\*\*", r"\1", ans.strip())
                return clean_ans
        except Exception as e:
            logger.debug("[WebSearchAgent] LLM synthesis error: %s", e)

        return fallback_text
