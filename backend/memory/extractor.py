"""
memory/extractor.py -- Phase 4: LLM-powered memory extraction.

Replaces the previous regex-only approach with a two-stage pipeline:
  1. Fast regex gate    -- cheap check: does this utterance LOOK like it
                          contains personal info? Avoids an LLM call on
                          every single message (questions, commands, etc.).
  2. LLM extraction    -- if the gate fires, call Ollama to extract
                          structured memories from natural language.
                          Falls back to regex extraction if Ollama is
                          unavailable or returns garbage.

Memory types (Goal 2)
---------------------
  identity        -- name, age, gender
  relationships   -- mother, father, brother, sister, spouse, friend
  education       -- college, school, degree, year, subject
  career          -- job, company, profession, role
  preferences     -- favourite things, likes, dislikes, hobbies
  health          -- allergies, conditions, fitness
  location        -- home city, country, address
  important_dates -- birthday, anniversary
  goals           -- ambitions, targets, projects
  contacts        -- phone, email
  skills          -- programming, languages, instruments
  facts           -- general personal facts (catch-all)

Importance scoring
------------------
  identity / relationships / health  -> 9
  education / career / location      -> 7
  preferences / important_dates      -> 6
  goals / skills / contacts          -> 5
  facts (catch-all)                  -> 4

Usage
-----
  from memory.extractor import MemoryExtractor
  extractor = MemoryExtractor(llm)   # llm = OllamaLLM instance or None

  candidates = extractor.extract(user_text)
  # Returns list of dicts:
  # [{'key': str, 'value': str, 'category': str, 'importance': int}]
"""
from __future__ import annotations

import json
import logging
import re
from typing import List, Dict, Optional

logger = logging.getLogger("bujji.extractor")

# ---------------------------------------------------------------------------
# Category metadata
# ---------------------------------------------------------------------------

CATEGORY_IMPORTANCE: Dict[str, int] = {
    "identity":       9,
    "relationships":  9,
    "health":         8,
    "education":      7,
    "career":         7,
    "location":       7,
    "preferences":    6,
    "important_dates": 6,
    "goals":          5,
    "skills":         5,
    "contacts":       5,
    "facts":          4,
}

# ---------------------------------------------------------------------------
# Stage 1: Fast regex gate
# Detects utterances that likely contain personal information.
# Only if this fires do we spend an LLM call on extraction.
# ---------------------------------------------------------------------------

_GATE_PATTERNS = [
    # Identity
    r"\b(my name is|call me|i am called|i'm called)\b",
    r"\bi am \d{1,2} years?\b",
    r"\bi'm \d{1,2} years?\b",
    # Relationships
    r"\b(my mother|my mom|my father|my dad|my brother|my sister|my wife|my husband"
    r"|my son|my daughter|my friend|my girlfriend|my boyfriend|my partner|my family)\b",
    # Education
    r"\b(i study|i'm studying|i am studying|my college|my school|my university"
    r"|my degree|i'm in (first|second|third|fourth|final) year"
    r"|i'm a student|i'm doing (btech|mtech|mba|bsc|msc|phd))\b",
    # Career
    r"\b(i work|i'm working|my job|my profession|my company|i am a|i'm a|i work at)\b",
    # Preferences / Favourites
    r"\b(my fav(ou?rite)?|i (love|like|enjoy|hate|dislike|prefer)"
    r"|i (can't stand|don't like)|i'm into)\b",
    # Location
    r"\b(i live in|i'm from|i am from|my (home|city|town|village|country|state)|i stay in)\b",
    # Health
    r"\b(i'm allergic|i have (diabetes|asthma|bp|blood pressure|heart)|my health|i take medicine)\b",
    # Dates
    r"\b(my birthday|born on|born in|my anniversary)\b",
    # Goals / Projects
    r"\b(i want to|my goal is|i'm planning|i'm building|my project|i dream of)\b",
    # Contacts
    r"\b(my (phone|mobile|email|number) (is|number))\b",
    # Skills
    r"\b(i know|i can|i'm good at|i'm learning|i know how to|i speak)\b",
    # Telugu patterns (romanized)
    r"\b(naa peru|maa amma|maa naanna|nenu|maa inti)\b",
]

_GATE_RE = re.compile(
    "|".join(_GATE_PATTERNS),
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Stage 2a: LLM extraction prompt
# ---------------------------------------------------------------------------

_EXTRACT_SYSTEM = """You are a personal information extractor for an AI assistant.
Your job: read the user's message and extract ALL personal facts.

Output ONLY valid JSON — a list of objects. Each object must have these fields:
  "key"      : short descriptive label (max 10 words, English)
  "value"    : the fact as stated (keep original phrasing, max 100 words)
  "category" : one of: identity, relationships, education, career, preferences,
               health, location, important_dates, goals, skills, contacts, facts
  "importance": integer 1-10 (10 = most important)

Rules:
- Extract ALL facts in a single pass.
- If no personal fact exists, return: []
- Do NOT infer or guess. Only extract what is explicitly stated.
- Keep "key" in English even if message is in Telugu.
- "value" should preserve the original words as much as possible.

Examples:
User: "My mother's name is Rajiti"
Output: [{"key":"mother name","value":"My mother's name is Rajiti","category":"relationships","importance":9}]

User: "My favorite hero is Mahesh Babu"
Output: [{"key":"favorite hero","value":"My favorite hero is Mahesh Babu","category":"preferences","importance":6}]

User: "I study AI and ML at SPSU in third year"
Output: [
  {"key":"college name","value":"I study at SPSU","category":"education","importance":7},
  {"key":"study subject","value":"I study AI and ML","category":"education","importance":7},
  {"key":"study year","value":"I am in third year","category":"education","importance":6}
]

User: "What is the weather?"
Output: []"""

_EXTRACT_USER_TEMPLATE = "Extract personal facts from this message:\n\"{text}\""

# ---------------------------------------------------------------------------
# Stage 2b: Regex fallback (broader than the original extractor)
# Used when Ollama is unavailable.
# ---------------------------------------------------------------------------

_FALLBACK_RULES = [
    # (pattern, category, importance)
    # Identity
    (r"\b(my name is|call me|i am called|i'm called)\s+(?P<v>\w+)", "identity", 9),
    # Relationships -- handles both "my mother is" and "my mother name is" and "my mother's name is"
    (r"\bmy mother(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 9),
    (r"\bmy (?:mom|amma)(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 9),
    (r"\bmy father(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 9),
    (r"\bmy (?:dad|nanna|daddy)(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 9),
    (r"\bmy brother(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 8),
    (r"\bmy sister(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 8),
    (r"\bmy wife(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 8),
    (r"\bmy husband(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,40})", "relationships", 8),
    (r"\bi have (a |one |two |three )?(?:brother|sister|child|children|son|daughter)", "relationships", 7),
    # Location
    (r"\bi live in\s+(?P<v>.{2,40})", "location", 7),
    (r"\bi(?:'m| am) from\s+(?P<v>.{2,40})", "location", 7),
    (r"\bi stay in\s+(?P<v>.{2,40})", "location", 7),
    # Preferences
    (r"\bmy (?:fav(?:ou?rite)?)\s+(?P<k>\w+(?:\s+\w+)?)\s+is\s+(?P<v>.{2,60})", "preferences", 6),
    (r"\bi (?:love|like|enjoy)\s+(?P<v>.{2,60})", "preferences", 5),
    (r"\bi (?:hate|dislike|can't stand|don't like)\s+(?P<v>.{2,60})", "preferences", 5),
    # Education
    (r"\bmy (?:college|university|school)(?:'?s?\s+name\s+)?(?:is|=)\s+(?P<v>.{2,60})", "education", 7),
    (r"\bi study\s+(?P<v>.{2,60})", "education", 7),
    (r"\bi(?:'m| am) (?:in|doing|studying)\s+(?P<v>.{2,60})", "education", 6),
    (r"\bmy (?:degree|course|programme)\s+is\s+(?P<v>.{2,60})", "education", 7),
    # Career
    (r"\bi work (?:at|for|in|with)\s+(?P<v>.{2,60})", "career", 7),
    (r"\bmy (?:job|profession|role|designation|work)\s+is\s+(?P<v>.{2,60})", "career", 7),
    (r"\bi(?:'m| am) a(?:n)?\s+(?P<v>\w+(?:\s+\w+){0,3})", "career", 6),
    # Dates
    (r"\bmy birthday is\s+(?P<v>.{2,40})", "important_dates", 7),
    (r"\bborn (?:on|in)\s+(?P<v>.{2,40})", "important_dates", 7),
    # Health
    (r"\bi(?:'m| am) allergic to\s+(?P<v>.{2,40})", "health", 8),
    (r"\bi have\s+(?P<v>diabetes|asthma|hypertension|bp|heart\s+\w+)", "health", 8),
    # Contacts
    (r"\bmy (?:phone|mobile|email|number)\s+(?:number\s+)?is\s+(?P<v>.{2,40})", "contacts", 6),
    # Skills
    (r"\bi(?:'m| am) (?:good at|skilled in|an expert in)\s+(?P<v>.{2,60})", "skills", 5),
    (r"\bi know (?:how to\s+)?(?P<v>.{2,60})", "skills", 5),
    (r"\bi speak\s+(?P<v>.{2,40})", "skills", 5),
    # Goals
    (r"\bmy goal is\s+(?P<v>.{2,60})", "goals", 5),
    (r"\bi want to\s+(?P<v>.{2,60})", "goals", 4),
    (r"\bi('m| am) planning to\s+(?P<v>.{2,60})", "goals", 4),
]




def _run_fallback(text: str) -> List[Dict]:
    """Regex-based extraction. Called when LLM is unavailable."""
    results = []
    low = text.lower()
    for pattern, category, importance in _FALLBACK_RULES:
        m = re.search(pattern, low, re.IGNORECASE)
        if m:
            # Use the full original sentence as the value for context
            words = text.split()
            key = " ".join(words[:10])[:80]
            value = text[:512]
            # If pattern has named group 'k' (for favourite X), refine key
            if "k" in m.groupdict() and m.group("k"):
                key = f"{m.group('k')} (favourite)"
            results.append({
                "key": key,
                "value": value,
                "category": category,
                "importance": importance,
            })
            break  # one match per utterance in fallback mode
    return results


# ---------------------------------------------------------------------------
# Main extractor class
# ---------------------------------------------------------------------------

class MemoryExtractor:
    """
    Two-stage memory extractor.

    Stage 1: Regex gate (cheap) -- determines if LLM call is worth it.
    Stage 2: LLM extraction (accurate) -- structured JSON output.
    Stage 2b: Fallback regex -- if LLM unavailable or returns garbage.

    Parameters
    ----------
    llm:
        OllamaLLM instance, or None (forces fallback-only mode).
    min_words:
        Minimum word count for a message to be considered for extraction.
    """

    def __init__(self, llm=None, min_words: int = 3):
        self._llm       = llm
        self._min_words = min_words

    def _gate_fires(self, text: str) -> bool:
        """Return True if the text likely contains personal information (fast regex check)."""
        return bool(_GATE_RE.search(text))

    def extract(self, text: str) -> List[Dict]:
        """
        Extract memory candidates from user utterance.

        Returns a list of dicts with keys:
            key, value, category, importance
        Returns [] if no personal information is found.
        """
        if not text or len(text.split()) < self._min_words:
            return []

        # Stage 1: gate check (fast, no LLM)
        if not _GATE_RE.search(text):
            return []

        # Stage 2: LLM extraction
        if self._llm is not None:
            try:
                return self._llm_extract(text)
            except Exception as e:
                logger.warning("LLM extraction failed (%s) — using fallback", e)

        # Stage 2b: regex fallback
        return _run_fallback(text)

    def _llm_extract(self, text: str) -> List[Dict]:
        """Call Ollama and parse the JSON response."""
        prompt = _EXTRACT_USER_TEMPLATE.format(text=text[:500])
        raw = self._llm.generate(
            user_message=prompt,
            history=None,
            extra_context="",
            tool_result=None,
            tool_name=None,
            detected_language="en",
            _override_system=_EXTRACT_SYSTEM,
        )
        return self._parse_llm_output(raw, text)

    def _parse_llm_output(self, raw: str, original_text: str) -> List[Dict]:
        """Parse JSON from LLM output, validate fields, apply importance defaults."""
        # Strip markdown fences if present
        clean = raw.strip()
        if clean.startswith("```"):
            clean = re.sub(r"```(?:json)?", "", clean).strip("`").strip()

        # Find the JSON array
        m = re.search(r"\[.*\]", clean, re.DOTALL)
        if not m:
            logger.debug("LLM extractor: no JSON array found in output: %r", clean[:200])
            return _run_fallback(original_text)

        try:
            data = json.loads(m.group())
        except json.JSONDecodeError as e:
            logger.debug("LLM extractor: JSON parse failed: %s — raw: %r", e, clean[:200])
            return _run_fallback(original_text)

        results = []
        for item in data:
            if not isinstance(item, dict):
                continue
            key   = str(item.get("key", "")).strip()[:128]
            value = str(item.get("value", "")).strip()[:1024]
            cat   = str(item.get("category", "facts")).strip().lower()
            if cat not in CATEGORY_IMPORTANCE:
                cat = "facts"
            imp = item.get("importance")
            if not isinstance(imp, int) or not (1 <= imp <= 10):
                imp = CATEGORY_IMPORTANCE.get(cat, 5)
            if key and value:
                results.append({
                    "key":        key,
                    "value":      value,
                    "category":   cat,
                    "importance": imp,
                })

        if results:
            logger.info(
                "MemoryExtractor: extracted %d memories from %r",
                len(results), original_text[:60],
            )
        return results
