"""
memory/summariser.py — Phase 4: LLM-based context compression.

When a SessionMemory's live window fills up and old turns are evicted,
ContextSummariser compresses those turns into a compact paragraph.
That paragraph is injected as extra_context into the LLM system prompt
so Bujji retains the gist of the earlier conversation without consuming
message-history token budget.

Design
------
- Summarisation is done synchronously in the voice loop thread.
  It's only triggered once per eviction batch, not every turn.
- The summariser reuses the same OllamaLLM instance to avoid loading
  a second model. The summarisation prompt is short, so latency is low.
- Summaries are written back to SessionMemory via set_overflow_summary().

Usage
-----
    from backend.memory.summariser import ContextSummariser
    from backend.memory.session    import SessionMemory
    from llm.ollama_llm            import OllamaLLM

    llm        = OllamaLLM()
    session    = SessionMemory(user_id="local", session_id="local-session")
    summariser = ContextSummariser(llm)

    # In voice loop, before every LLM call:
    if session.needs_summarisation():
        summary = summariser.summarise(session.get_overflow_turns_text())
        session.set_overflow_summary(summary)

    extra_ctx = session.get_overflow_summary() or ""
    reply = llm.generate(
        user_message=text,
        history=session.get_history(),
        extra_context=extra_ctx,
        detected_language=lang,
    )
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Summarisation prompt — short, focused, bilingual-safe.
_SUMMARISE_SYSTEM = (
    "You are a conversation summariser. "
    "The user speaks English and Telugu. "
    "Compress the conversation excerpt below into 2-4 sentences that capture "
    "the key topics, facts, and user preferences mentioned. "
    "Write in English regardless of the original language. "
    "Be factual and concise — this summary will be shown to an AI assistant "
    "as background context."
)

_SUMMARISE_PROMPT_TEMPLATE = (
    "Summarise the following conversation excerpt in 2-4 sentences:\n\n"
    "{turns_text}\n\n"
    "Summary:"
)


class ContextSummariser:
    """
    Uses OllamaLLM to compress old conversation turns into a paragraph.

    The summariser runs the same Ollama model that handles responses,
    so no extra RAM is required. Summarisation is only triggered when
    overflow turns exist and the summary is dirty.

    Parameters
    ----------
    llm:
        The OllamaLLM instance to use for summarisation.
        Uses a dedicated system prompt — does NOT affect the main voice loop.
    max_chars:
        Hard truncation applied to `turns_text` before sending to the LLM.
        Prevents runaway token consumption if overflow grows very large.
        Default 2000 characters (~500 tokens).
    """

    def __init__(self, llm, max_chars: int = 2000):
        self._llm       = llm
        self._max_chars = max_chars

    def summarise(self, turns_text: str) -> str:
        """
        Summarise `turns_text` (the plain-text representation of overflow turns).

        Parameters
        ----------
        turns_text:
            Output of SessionMemory.get_overflow_turns_text().
            Multi-line string of "User: ... Bujji: ..." exchanges.

        Returns
        -------
        str: A 2-4 sentence summary in English.
             Falls back to a trimmed version of the raw text if the LLM call fails.
        """
        if not turns_text or not turns_text.strip():
            return ""

        # Hard-truncate to avoid blowing the context budget.
        truncated = turns_text[: self._max_chars]
        if len(turns_text) > self._max_chars:
            logger.debug(
                "ContextSummariser: turns_text truncated %d → %d chars",
                len(turns_text), self._max_chars,
            )

        prompt = _SUMMARISE_PROMPT_TEMPLATE.format(turns_text=truncated)

        try:
            # Use a dedicated system prompt and no history for summarisation.
            # Pass detected_language="en" — summaries are always in English.
            # Enforce a strict 3.5s timeout so cloud latency spikes never block the live voice turn.
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                fut = executor.submit(
                    self._llm.generate,
                    user_message=prompt,
                    history=None,
                    extra_context="",
                    tool_result=None,
                    tool_name=None,
                    detected_language="en",
                    _override_system=_SUMMARISE_SYSTEM,
                )
                summary = fut.result(timeout=3.5)
            summary = (summary or "").strip()
            if summary:
                logger.info(
                    "ContextSummariser: summarised %d chars → %d chars",
                    len(turns_text), len(summary),
                )
                return summary

        except Exception as e:
            logger.warning(
                "ContextSummariser: LLM summarisation skipped/timed out (%s). "
                "Using truncated raw text as fallback.", e,
            )
            # Fallback: return a trimmed version of the raw text
            return truncated[:400] + ("..." if len(truncated) > 400 else "")
