"""
stt/resolver.py -- Fuzzy command resolution using rapidfuzz for Bujji.

Matches STT transcripts against known contacts and app names.
Solves the problem where quiet or fast speech results in slight misrecognitions
(e.g., "call Kartik" -> "call Karthik", "open whatsap" -> "open whatsapp").

When a match is above the confidence threshold (default 85), it cleanly resolves
to the canonical target. If two candidate matches are too close or the score is
borderline, it flags the command as ambiguous so Bujji can ask for confirmation
instead of blindly guessing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from rapidfuzz import fuzz, process

from stt.config import STTConfig, get_stt_config

logger = logging.getLogger("bujji.stt.resolver")

# Regex to capture "call <name>" / "phone <name>" / "dial <name>"
_CALL_COMMAND_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:please\s+|can\s+you\s+)?(?:call|phone|dial|ring)\s+(?:to\s+)?(?P<target>.+?)(?:\s+(?:please|now))?$",
    re.IGNORECASE,
)

# Regex to capture "open <app>" / "launch <app>" / "start <app>" / "run <app>"
_OPEN_COMMAND_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:please\s+|can\s+you\s+)?(?:open|launch|start|run|show)\s+(?:the\s+|my\s+|an?\s+)?(?P<target>.+?)(?:\s+app(?:lication)?)?(?:\s+(?:please|now))?$",
    re.IGNORECASE,
)


@dataclass
class ResolutionResult:
    """Structured result of fuzzy command resolution."""
    status: str                         # "resolved", "ambiguous", "unmatched"
    original_text: str
    resolved_text: str
    target_type: Optional[str] = None   # "contact" or "app"
    target_raw: Optional[str] = None
    target_canonical: Optional[str] = None
    score: float = 0.0
    candidates: List[Tuple[str, float]] = field(default_factory=list)
    confirmation_question: Optional[str] = None

    @property
    def is_resolved(self) -> bool:
        return self.status == "resolved"

    @property
    def is_ambiguous(self) -> bool:
        return self.status == "ambiguous"


class FuzzyCommandResolver:
    """
    Fuzzy entity and command resolver backed by rapidfuzz.
    """

    def __init__(self, config: Optional[STTConfig] = None):
        self.config = config or get_stt_config()
        self.known_contacts = list(self.config.known_contacts)
        self.known_apps = list(self.config.known_apps)
        self.threshold = self.config.fuzzy_threshold
        self.ambiguity_margin = self.config.fuzzy_ambiguity_margin

    def add_contact(self, name: str) -> None:
        """Add a contact to the known contacts list."""
        if name and name not in self.known_contacts:
            self.known_contacts.append(name)

    def add_app(self, name: str) -> None:
        """Add an app name to the known apps list."""
        low = name.lower().strip()
        if low and low not in self.known_apps:
            self.known_apps.append(low)

    def match_contact(self, raw_name: str) -> Tuple[Optional[str], float, List[Tuple[str, float]], bool]:
        """
        Fuzzy match a spoken contact name against known_contacts.
        Returns: (best_match, best_score, candidate_list, is_ambiguous)
        """
        if not raw_name or not self.known_contacts:
            return None, 0.0, [], False

        cleaned = raw_name.strip()
        # Extract top 3 candidates
        results = process.extract(
            cleaned,
            self.known_contacts,
            scorer=fuzz.WRatio,
            limit=3,
        )
        if not results:
            return None, 0.0, [], False

        candidates = [(match, float(score)) for match, score, _ in results]
        best_match, best_score = candidates[0]

        # Ambiguity check: if top 2 candidates have high scores within ambiguity_margin
        is_ambiguous = False
        if len(candidates) > 1:
            second_match, second_score = candidates[1]
            cand1, cand2 = best_match.lower(), second_match.lower()
            # Synonym groups that refer to the exact same app:
            synonym_groups = [
                {"chrome", "google chrome"},
                {"edge", "microsoft edge"},
                {"teams", "microsoft teams"},
                {"vscode", "vs code", "visual studio code"},
                {"store", "microsoft store"},
                {"phone link", "your phone"},
            ]
            are_synonyms = any(cand1 in g and cand2 in g for g in synonym_groups)
            if (
                not are_synonyms
                and second_score >= (self.threshold - 10.0)
                and abs(best_score - second_score) <= self.ambiguity_margin
                and cand1 != cand2
            ):
                is_ambiguous = True

        return best_match, best_score, candidates, is_ambiguous

    def match_app(self, raw_app: str) -> Tuple[Optional[str], float, List[Tuple[str, float]], bool]:
        """
        Fuzzy match a spoken app name against known_apps.
        Returns: (best_match, best_score, candidate_list, is_ambiguous)
        """
        if not raw_app or not self.known_apps:
            return None, 0.0, [], False

        cleaned = raw_app.lower().strip()
        # Guard against short-substring WRatio inflation (e.g. 'Market AI PPPT' matching 'claude ai' at 85.5 via 'ai').
        if len(cleaned) <= 4:
            scorer = fuzz.QRatio
        elif len(cleaned.split()) >= 2:
            scorer = fuzz.token_sort_ratio
        else:
            scorer = fuzz.WRatio
        results = process.extract(
            cleaned,
            self.known_apps,
            scorer=scorer,
            limit=3,
        )
        if not results:
            return None, 0.0, [], False

        candidates = [(match, float(score)) for match, score, _ in results]
        best_match, best_score = candidates[0]

        # Extra token guard: multi-word queries sharing only a generic token like 'ai' must NOT match an app.
        if len(cleaned.split()) >= 2 and best_score < 95.0:
            generic = {"ai", "app", "my", "the", "pro", "new", "open", "code"}
            q_toks = {t for t in re.findall(r"[a-z0-9]+", cleaned) if t not in generic}
            c_toks = {t for t in re.findall(r"[a-z0-9]+", best_match.lower()) if t not in generic}
            if q_toks and c_toks and not (q_toks & c_toks):
                best_score = min(best_score, 40.0)
                candidates[0] = (best_match, best_score)

        is_ambiguous = False
        if len(candidates) > 1:
            second_match, second_score = candidates[1]
            cand1, cand2 = best_match.lower(), second_match.lower()
            # Synonym groups that refer to the exact same app:
            synonym_groups = [
                {"chrome", "google chrome"},
                {"edge", "microsoft edge"},
                {"teams", "microsoft teams"},
                {"vscode", "vs code", "visual studio code"},
                {"store", "microsoft store"},
                {"phone link", "your phone"},
            ]
            are_synonyms = any(cand1 in g and cand2 in g for g in synonym_groups)
            if (
                not are_synonyms
                and second_score >= (self.threshold - 10.0)
                and abs(best_score - second_score) <= self.ambiguity_margin
                and cand1 != cand2
            ):
                is_ambiguous = True

        return best_match, best_score, candidates, is_ambiguous

    def resolve(self, text: str) -> ResolutionResult:
        """
        Analyze and resolve a transcript.
        If a command like 'call Kartik' or 'open whatsap' is detected,
        resolves to canonical entity and replaces it cleanly in text.
        """
        clean_text = text.strip()
        if not clean_text:
            return ResolutionResult(status="unmatched", original_text="", resolved_text="")

        # Pre-normalize known common speech recognition artifacts (Buzzy -> Bujji, ChatGPT, WhatsApp, YouTube)
        from brain.wake_normalizer import canonicalize_asr_text
        clean_text = canonicalize_asr_text(clean_text)

        # ── 1. Check CALL commands ──────────────────────────────────────────
        call_match = _CALL_COMMAND_RE.match(clean_text)
        if call_match:
            raw_contact = call_match.group("target").strip()
            best_match, best_score, candidates, is_ambiguous = self.match_contact(raw_contact)

            if best_match and best_score >= self.threshold:
                if is_ambiguous:
                    cand_names = " or ".join([c[0] for c in candidates[:2]])
                    return ResolutionResult(
                        status="ambiguous",
                        original_text=clean_text,
                        resolved_text=clean_text,
                        target_type="contact",
                        target_raw=raw_contact,
                        target_canonical=best_match,
                        score=best_score,
                        candidates=candidates,
                        confirmation_question=f"Did you mean to call {cand_names}?",
                    )
                # Resolved with high confidence
                resolved_text = re.sub(
                    re.escape(raw_contact), best_match, clean_text, count=1, flags=re.IGNORECASE
                )
                logger.info(
                    "[Fuzzy Resolver] Contact resolved: '%s' -> '%s' (score=%.1f)",
                    raw_contact, best_match, best_score
                )
                return ResolutionResult(
                    status="resolved",
                    original_text=clean_text,
                    resolved_text=resolved_text,
                    target_type="contact",
                    target_raw=raw_contact,
                    target_canonical=best_match,
                    score=best_score,
                    candidates=candidates,
                )

            # Borderline score (between 65 and threshold)
            if best_match and 65.0 <= best_score < self.threshold:
                return ResolutionResult(
                    status="ambiguous",
                    original_text=clean_text,
                    resolved_text=clean_text,
                    target_type="contact",
                    target_raw=raw_contact,
                    target_canonical=best_match,
                    score=best_score,
                    candidates=candidates,
                    confirmation_question=f"Did you mean to call {best_match}?",
                )

        # ── 2. Check OPEN / APP commands ────────────────────────────────────
        open_match = _OPEN_COMMAND_RE.match(clean_text)
        if open_match:
            raw_app = open_match.group("target").strip()
            # If compound command, browser query, or autonomous OS/terminal/test/file task, never fuzzy-truncate or misroute as an app
            if re.search(r"\b(?:and|then|play|search|find|send|watch|type|with)\b", raw_app, re.I) or \
               re.search(r"\b(?:in|on|with|using)\s+(?:chrome|google chrome|edge|microsoft edge|firefox|brave|browser)\b", raw_app, re.I) or \
               re.search(r"\b(?:test|tests|pytest|code|script|terminal|powershell|cmd|backend|build|process|processes|cpu|ram|memory|disk|file|files|folder|downloads?|desktop|doc|docs|pdf|pdfs|ppt|pptx|pppt|presentation|presentations|slide|slides|deck|excel|xlsx|sheet|sheets|report|log|logs|git)\b", clean_text, re.I):
                return ResolutionResult(status="unmatched", original_text=clean_text, resolved_text=clean_text)

            # Ignore URL-like or system commands
            if not raw_app.startswith(("http", "www.")) and raw_app not in ("camera", "timer", "alarm"):
                best_match, best_score, candidates, is_ambiguous = self.match_app(raw_app)

                if best_match and best_score >= self.threshold:
                    if is_ambiguous:
                        cand_names = " or ".join([c[0] for c in candidates[:2]])
                        return ResolutionResult(
                            status="ambiguous",
                            original_text=clean_text,
                            resolved_text=clean_text,
                            target_type="app",
                            target_raw=raw_app,
                            target_canonical=best_match,
                            score=best_score,
                            candidates=candidates,
                            confirmation_question=f"Did you mean {cand_names}?",
                        )

                    # Resolved with high confidence
                    resolved_text = re.sub(
                        re.escape(raw_app), best_match, clean_text, count=1, flags=re.IGNORECASE
                    )
                    logger.info(
                        "[Fuzzy Resolver] App resolved: '%s' -> '%s' (score=%.1f)",
                        raw_app, best_match, best_score
                    )
                    return ResolutionResult(
                        status="resolved",
                        original_text=clean_text,
                        resolved_text=resolved_text,
                        target_type="app",
                        target_raw=raw_app,
                        target_canonical=best_match,
                        score=best_score,
                        candidates=candidates,
                    )

                if best_match and 65.0 <= best_score < self.threshold:
                    return ResolutionResult(
                        status="ambiguous",
                        original_text=clean_text,
                        resolved_text=clean_text,
                        target_type="app",
                        target_raw=raw_app,
                        target_canonical=best_match,
                        score=best_score,
                        candidates=candidates,
                        confirmation_question=f"Did you mean to open {best_match}?",
                    )

        return ResolutionResult(
            status="unmatched",
            original_text=clean_text,
            resolved_text=clean_text,
        )


# Global singleton
_DEFAULT_RESOLVER: Optional[FuzzyCommandResolver] = None


def get_command_resolver() -> FuzzyCommandResolver:
    """Return singleton instance of FuzzyCommandResolver."""
    global _DEFAULT_RESOLVER
    if _DEFAULT_RESOLVER is None:
        _DEFAULT_RESOLVER = FuzzyCommandResolver()
    return _DEFAULT_RESOLVER
