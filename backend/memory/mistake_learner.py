"""
memory/mistake_learner.py -- Bujji Closed-Loop Experiential Mistake Learner.

Ensures Bujji never repeats the same mistake twice:
1. Stores diagnosed failures and user corrections permanently in SQLite.
2. Dynamically queries relevant past lessons during agent dispatch and prompt generation.
3. Enforces corrective behaviors across code generation, web searching, lifestyle concierge, and OS automation.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("bujji.memory.mistake_learner")

_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "bujji_memory.db"


class MistakeLearner:
    """Manages Bujji's repository of learned mistakes and corrective behaviors."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or _DB_PATH
        self._init_db()
        self._seed_core_rules()

    def _get_conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path), timeout=5.0)

    def _init_db(self) -> None:
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS bujji_learned_mistakes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL,
                        trigger_pattern TEXT NOT NULL,
                        past_mistake TEXT NOT NULL,
                        correct_behavior TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        hit_count INTEGER DEFAULT 0,
                        UNIQUE(category, trigger_pattern)
                    )
                    """
                )
                conn.commit()
        except Exception as e:
            logger.error("[MistakeLearner] Failed to initialize DB: %s", e)

    def _seed_core_rules(self) -> None:
        """Pre-seed essential architectural lessons learned from system testing and user corrections."""
        core_rules = [
            (
                "food_concierge",
                r"\b(?:hungry|starving|food|biryani|lunch|dinner)\b",
                "Only responded conversationally without opening food platforms.",
                "MUST IMMEDIATELY open Swiggy in the browser with top-rated Biryani and ask if Zomato is preferred.",
            ),
            (
                "travel_concierge",
                r"\b(?:travel|travell|flight|udaipur|trip|makemytrip|vacation)\b",
                "Ignored travel requests or gave generic text without flight search.",
                "MUST IMMEDIATELY open MakeMyTrip and Google Flights with destination flights, and ask for travel dates and hotels.",
            ),
            (
                "web_search_distillation",
                r"\b(?:search\s+about|gross|box\s+office|tell\s+me\s+what\s+is)\b",
                "Searched the user's conversational sentence verbatim ('search about X and tell me Y') returning 0 results.",
                "MUST distill search keywords (e.g. 'paradise movie box office gross'), extract live snippets, and directly answer with exact numbers.",
            ),
            (
                "contact_multi_search",
                r"\b(?:mamahia|mamaya|mama|call)\b",
                "Searched only one phonetic spelling and failed when contact name had spelling variation.",
                "MUST generate and search every possibility ('Mamahia', 'Mamaya', 'Mama', 'Mavayya') until contact is found.",
            ),
            (
                "windows_code_generation",
                r"\b(?:snake|game|animated|curses|python\s+code)\b",
                "Imported Unix curses module on Windows causing ModuleNotFoundError crash.",
                "ALWAYS use pygame or tkinter for Windows desktop games and GUI tools; never rely on Unix curses.",
            ),
            (
                "visual_element_clicking",
                r"\b(?:click\s+on|move\s+cursor\s+to|click\s+close)\b",
                "Blindly clicked at random cursor position or pretended to click without locating the element.",
                "MUST use vision_click (UIA + Gemini Vision) to locate the exact (x, y) coordinates of the named target before clicking.",
            ),
            (
                "universal_typing",
                r"\b(?:type|write)\b",
                "Only typed in Notepad because pynput virtual keys were dropped in webview/Antigravity boards.",
                "MUST use type_text_anywhere with Win32 clipboard paste and Unicode SendInput to type into ANY active field on screen.",
            ),
            (
                "search_and_show_on_screen",
                r"\b(?:show\s+it\s+to\s+me|show\s+me|points?|restaurants?)\b",
                "Only spoke search results without visually displaying them when user asked to show it.",
                "MUST open Google Maps or Google Search in the browser to visually display the places and restaurants on screen.",
            ),
        ]

        try:
            with self._get_conn() as conn:
                for cat, trig, mistake, correct in core_rules:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO bujji_learned_mistakes
                        (category, trigger_pattern, past_mistake, correct_behavior)
                        VALUES (?, ?, ?, ?)
                        """,
                        (cat, trig, mistake, correct),
                    )
                conn.commit()
        except Exception as e:
            logger.debug("[MistakeLearner] Core rule seed error: %s", e)

    def record_learned_mistake(
        self,
        category: str,
        trigger_pattern: str,
        past_mistake: str,
        correct_behavior: str,
    ) -> None:
        """Records a new diagnosed mistake and its verified correct behavior."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO bujji_learned_mistakes
                    (category, trigger_pattern, past_mistake, correct_behavior)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(category, trigger_pattern) DO UPDATE SET
                        past_mistake = excluded.past_mistake,
                        correct_behavior = excluded.correct_behavior,
                        hit_count = hit_count + 1
                    """,
                    (category, trigger_pattern, past_mistake, correct_behavior),
                )
                conn.commit()
                logger.info("[MistakeLearner] Recorded learned mistake for category: %s", category)
        except Exception as e:
            logger.error("[MistakeLearner] Record mistake failed: %s", e)

    def get_relevant_rules(self, utterance: str) -> List[Dict[str, str]]:
        """Returns all learned mistake rules matching the current user utterance."""
        raw = utterance.strip().lower()
        matched: List[Dict[str, str]] = []

        try:
            with self._get_conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT id, category, trigger_pattern, past_mistake, correct_behavior FROM bujji_learned_mistakes")
                for row in cur.fetchall():
                    rid, cat, pattern, mistake, correct = row
                    try:
                        if re.search(pattern, raw, re.I):
                            matched.append({
                                "id": rid,
                                "category": cat,
                                "past_mistake": mistake,
                                "correct_behavior": correct,
                            })
                            # Increment hit count
                            conn.execute("UPDATE bujji_learned_mistakes SET hit_count = hit_count + 1 WHERE id = ?", (rid,))
                    except Exception:
                        pass
                conn.commit()
        except Exception as e:
            logger.debug("[MistakeLearner] Query rules error: %s", e)

        return matched

    def format_prompt_injection(self, utterance: str) -> str:
        """Formats matched learned rules into a concise prompt block for LLM / Agent steering."""
        rules = self.get_relevant_rules(utterance)
        if not rules:
            return ""

        lines = ["\nCRITICAL EXPERIENTIAL RULES (Past Mistakes to NEVER Repeat):"]
        for r in rules:
            lines.append(f"- RULE ({r['category']}): DO NOT {r['past_mistake']}. INSTEAD: {r['correct_behavior']}")
        return "\n".join(lines)


# Global singleton
mistake_learner = MistakeLearner()
