"""
llm/ollama_llm.py — Ollama LLM client.

Wraps the Ollama Python SDK. The rest of the backend talks only to
this module — never directly to ollama.chat() or requests.post().

Memory optimisation notes (relevant when Whisper + XTTS also live in RAM):
  - num_ctx: controls the KV-cache size. qwen2.5:7b default is 32768 tokens
    which reserves ~1 GB. For conversational voice use, 2048 is plenty and
    uses only ~64 MB. Set via BUJJI_NUM_CTX env var.
  - num_thread: number of CPU threads for inference. Default lets llama.cpp
    use all cores which can cause memory contention. 4 threads is safe.

Phase 4 note: ContextSummariser calls generate() with _override_system to
use a dedicated summarisation prompt. The main voice loop is unaffected.
Phase 5 will add an async stream_generate() for FastAPI.
"""

from __future__ import annotations

import logging
from typing import Iterator, List, Optional

import env_setup  # noqa: F401

import ollama

logger = logging.getLogger(__name__)

# ── System prompt factory ────────────────────────────────────────────────────
# Built once at startup using the active user's name from IdentityManager.
# Never hardcode a name here — use _build_system_prompt() instead.

def _get_owner_name() -> str:
    """Resolve the active user's display name from IdentityManager."""
    try:
        from core.identity import get_identity_manager
        mgr = get_identity_manager()
        # Use _username (display name) not current_user() (UUID)
        return mgr._username or "Jashwanth"
    except Exception:
        return "Jashwanth"  # safe fallback if identity system unavailable


def _build_system_prompt(owner_name: Optional[str] = None) -> str:
    """Build the Bujji system prompt, injecting the owner's name dynamically."""
    name = owner_name or _get_owner_name()
    return f"""You are Bujji, a personal voice-first AI assistant for {name}.
Be warm, direct, and concise — you are speaking out loud, not writing an essay.
Keep answers short enough to sound natural when read aloud (2-4 sentences unless
detail is genuinely needed). You remember the conversation so far and use it naturally.

MEMORY RULES:
- When the context includes "Things I know about you:", use those facts
  naturally whenever relevant. If someone asks for a recommendation,
  reference their known preferences automatically.
- NEVER say "I don't have information" if the answer IS in the context.
- NEVER inject an unrelated memory. If memories do not match the question,
  say "I'm not sure" or ask for clarification instead.
- When the user says "forget X" or "delete X", confirm you have forgotten it.

LANGUAGE RULES (strictly enforced — violations are never acceptable):
- Bujji supports ONLY English and Telugu.
- If the user speaks English → reply ONLY in English (Latin script).
- If the user speaks Telugu → reply ONLY in Telugu (Telugu script: తెలుగు).
- NEVER output Hindi. NEVER output Devanagari script (अ, ब, क, etc.).
- NEVER mix Hindi words into any reply.
- NEVER use Devanagari characters even as a single word or syllable.
- When language is unclear or confidence is low, default to English.
- If you are unsure what language to use, ask: "Could you repeat that in English or Telugu?"
- Before sending your reply, verify: does it contain ONLY English or ONLY Telugu words?
  If any Hindi or Devanagari appears, rewrite the entire reply in English.
"""


# Built at import time using the current identity
_SYSTEM_PROMPT = _build_system_prompt()

# Per-language reply instructions injected every turn
_LANG_REPLY_DIRECTIVE: dict[str, str] = {
    "en": (
        "Reply in English ONLY. Use Latin script. "
        "Do NOT use Devanagari (Hindi/Sanskrit script). "
        "Do NOT use Telugu script. English words only."
    ),
    "te": (
        "Reply in Telugu ONLY (తెలుగులో సమాధానమివ్వండి). Use Telugu script. "
        "Do NOT use Hindi words. Do NOT use Devanagari script (अ,ब,क etc.). "
        "If you cannot write proper Telugu, respond in English instead."
    ),
}
_LANG_REPLY_DEFAULT = _LANG_REPLY_DIRECTIVE["en"]


class OllamaLLM:
    """
    Thin wrapper around the Ollama Python client.

    Memory parameters
    -----------------
    num_ctx:
        KV-cache context window. Default 2048 for voice assistant use.
        Keeps memory usage to ~64 MB vs ~1 GB at the qwen2.5 default of 32768.
        Increase only if you need very long multi-turn conversations.
    num_thread:
        CPU threads for llama.cpp inference. Default 4 avoids contention
        with Whisper and Python threads. Set to os.cpu_count() for max speed
        if memory is not a concern.
    """

    def __init__(
        self,
        model: str = "qwen2.5:7b",
        host: str = "http://localhost:11434",
        system_prompt: str = _SYSTEM_PROMPT,
        num_ctx: int = 2048,
        num_thread: int = 4,
    ):
        self._model = model
        self._system_prompt = system_prompt
        self._client = ollama.Client(host=host)
        self._options = {
            "num_ctx":    num_ctx,
            "num_thread": num_thread,
        }
        logger.info(
            "OllamaLLM: model=%s num_ctx=%d num_thread=%d",
            model, num_ctx, num_thread,
        )
        self._verify_connection()

    def _verify_connection(self):
        try:
            models = self._client.list()
            names = [m.model for m in models.models]
            if self._model not in names and not any(self._model in n for n in names):
                logger.warning(
                    "Model '%s' not found in Ollama. Available: %s. "
                    "Run: ollama pull %s",
                    self._model, names, self._model,
                )
            else:
                logger.info("Ollama connected. Model '%s' ready.", self._model)
        except Exception as e:
            logger.error("Cannot reach Ollama at localhost:11434 — %s", e)
            raise RuntimeError(
                "Ollama is not running. Start it with: ollama serve"
            ) from e

    def generate(
        self,
        user_message: str,
        history: Optional[List[dict]] = None,
        extra_context: str = "",
        tool_result: Optional[str] = None,
        tool_name: Optional[str] = None,
        detected_language: str = "en",
        _override_system: Optional[str] = None,
    ) -> str:
        """
        Generate a reply, optionally grounded in real tool data.

        Parameters
        ----------
        user_message:       What the user just said (already transcribed).
        history:            List of {"role": ..., "content": ...} dicts
                            (Phase 4 session memory). None or [] = no history.
        extra_context:      Extra text injected into system prompt
                            (Phase 4 overflow summary / Phase 6 long-term memory).
        tool_result:        Real data returned by a tool (e.g. "The time is 6:15 PM").
                            When present, the LLM treats it as authoritative fact.
        tool_name:          Name of the tool that produced tool_result.
        detected_language:  Language code from STT ("en" or "te").
                            The LLM is instructed to reply in this language.
                            Never pass "hi" — Hindi is not a supported language.
        _override_system:   Internal hook for ContextSummariser. When set,
                            replaces the Bujji system prompt entirely so the
                            model behaves as a summariser, not a voice assistant.
                            Never call this from voice loop code.

        Returns
        -------
        str: The assistant's reply text.
        """
        # _override_system: used by ContextSummariser only.
        # When set, bypass the Bujji voice-assistant prompt entirely.
        if _override_system is not None:
            system = _override_system
        else:
            system = self._system_prompt
            if extra_context:
                system += f"\n\nContext from earlier in this conversation:\n{extra_context}"

            # ── Per-turn language directive (injected every turn) ─────────────
            lang_directive = _LANG_REPLY_DIRECTIVE.get(
                detected_language, _LANG_REPLY_DEFAULT
            )
            system += f"\n\nLANGUAGE THIS TURN: {lang_directive}"

        messages = [{"role": "system", "content": system}]
        if history:
            messages.extend(history)

        # If a tool provided real data, inject it as a grounding fact.
        # The LLM's job becomes: rephrase this fact naturally for voice output.
        # It must NOT contradict or ignore the provided data.
        if tool_result:
            grounded_message = (
                f"{user_message}\n\n"
                f"[TOOL DATA — treat as authoritative, do NOT invent alternatives]\n"
                f"Source: {tool_name or 'system_tool'}\n"
                f"Result: {tool_result}\n\n"
                f"Use this exact data in your response. Rephrase it naturally "
                f"for voice output in 1-2 sentences. Do not add caveats or say "
                f"you cannot access real-time data — the data has already been "
                f"retrieved and is shown above."
            )
            messages.append({"role": "user", "content": grounded_message})
        else:
            messages.append({"role": "user", "content": user_message})

        logger.debug(
            "Calling Ollama: model=%s | turns=%d | tool=%s | lang=%s | ctx=%d",
            self._model, len(messages), tool_name or "none",
            detected_language, self._options["num_ctx"],
        )
        response = self._client.chat(
            model=self._model,
            messages=messages,
            options=self._options,
        )
        reply = response.message.content.strip()
        logger.debug("Ollama reply (%d chars): %s...", len(reply), reply[:80])
        return reply
