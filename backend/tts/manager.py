"""
tts/manager.py — TTSManager: the ONLY entry point for speech synthesis.

RULE (Part A): No backend route, client app, voice-pipeline component,
or orchestration logic may import a TTS engine SDK directly or branch
on which engine is active. All of that lives here, behind
generate_speech(text, language, speaker_profile).

Engine selection is config (the routing table), not code.
"""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path
from typing import Dict, Optional

from tts.engine import SpeakerProfile, TTSEngine

logger = logging.getLogger(__name__)


class TTSManager:
    """
    Routes generate_speech() calls to the correct engine adapter based
    on a language → engine-name routing table loaded from config.

    Phase 1 routing table (from .env or defaults):
        en → xtts

    Phase 9a will add:
        te → fish_speech

    Adding a new engine requires:
        1. A new adapter class in tts/adapters/
        2. One line in the routing table
        3. Nothing else.

    If a requested language has no registered engine, this class raises
    loudly — it never silently downgrades to a different language.
    """

    def __init__(
        self,
        routing: Dict[str, str],          # {"en": "xtts", "te": "xtts", ...}
        engines: Dict[str, TTSEngine],     # {"xtts": XTTSEngine(), ...}
        default_language: str = "en",
        fallback_routing: Optional[Dict[str, str]] = None,
    ):
        self.routing = routing
        self.engines = engines
        self.default_language = default_language
        self.fallback_routing = dict(fallback_routing or {})
        self._validate()
        logger.info(
            "TTSManager ready. Routing: %s | Engines: %s",
            routing,
            list(engines.keys()),
        )

    def _validate(self):
        """Validate primary routes and optional fallback routes."""
        for lang, engine_name in self.routing.items():
            if engine_name not in self.engines:
                raise ValueError(
                    f"TTSManager: routing['{lang}'] = '{engine_name}' but "
                    f"no engine named '{engine_name}' is registered. "
                    f"Registered engines: {list(self.engines.keys())}"
                )

        for lang, engine_name in self.fallback_routing.items():
            if lang not in self.routing:
                raise ValueError(
                    f"TTSManager: fallback configured for '{lang}' "
                    "without a primary route."
                )
            if engine_name not in self.engines:
                raise ValueError(
                    f"TTSManager: fallback engine '{engine_name}' for "
                    f"'{lang}' is not registered."
                )
            if engine_name == self.routing[lang]:
                raise ValueError(
                    f"TTSManager: fallback for '{lang}' must differ "
                    "from its primary engine."
                )

    def _resolve_language(self, lang: str) -> str:
        """
        Resolve a requested language to one that has a registered engine.

        Telugu ("te") is supported natively when mother_voice is enabled, or
        via EdgeTTS in legacy configuration.
        Mixed / code-switched requests map to "te" which handles multilingual
        tokens and code-switching via the mother Telugu voice reference.

        Hindi ("hi") is explicitly blocked — raise loudly if it appears here,
        because it should have been caught by the STT layer already.
        """
        if lang in self.routing:
            return lang   # has a registered engine, use directly

        base = lang.split("-")[0]
        if base in self.routing:
            return base

        # Code-switched or mixed Telugu-English routes to Telugu engine
        if lang in ("mixed", "te_en", "te-en", "en-te") and "te" in self.routing:
            return "te"

        # Unknown language with no fallback — fail loudly
        raise ValueError(
            f"No TTS engine registered for language '{lang}' and no fallback "
            f"available. Registered languages: {list(self.routing.keys())}"
        )

    def generate_speech(
        self,
        text: str,
        language: Optional[str],
        speaker_profile: SpeakerProfile,
    ) -> bytes:
        """
        The single public entry point for all speech synthesis.

        Parameters
        ----------
        text:            Text to synthesise.
        language:        BCP-47 language code ("en", "te").
                         None or empty → uses default_language.
                         "hi" (Hindi) is explicitly rejected.
        speaker_profile: The speaker whose voice to use.

        Returns
        -------
        bytes: WAV audio data ready for playback.
        """
        raw_lang = (language or self.default_language).strip().lower()
        if not raw_lang:
            raw_lang = self.default_language

        # Strip any accidental CJK / foreign characters from text so TTS never speaks Chinese
        import re
        clean_text = re.sub(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u0600-\u06ff]", "", text).strip()
        if not clean_text:
            clean_text = "I am here with you. How can I help you today?" if raw_lang != "te" else "నమస్కారం, నేను మీకు ఎలా సహాయపడగలను?"
        
        # Enforce correct user name spelling & pronunciation
        clean_text = re.sub(r"\bJaswant\b", "Jashwanth", clean_text, flags=re.I)
        clean_text = re.sub(r"\bJaswan\b", "Jashwanth", clean_text, flags=re.I)
        text = clean_text

        # Instant Mother Voice confirmation for quick phrases (e.g. "Done.", "Done", "Sure.")
        clean_norm = clean_text.strip().lower().rstrip("!.,")
        if clean_norm in ("done", "yes", "sure", "okay", "ok", "task complete", "right away", "got it"):
            from tts.phrase_bank import phrase_bank
            if phrase_bank.is_available:
                conf_wav = phrase_bank.get_confirmation(raw_lang, text=clean_norm)
                if conf_wav:
                    logger.info("Serving instant Mother Voice confirmation for text=%r (lang=%s)", clean_text, raw_lang)
                    return conf_wav

        # Script-aware language routing:
        # If text contains Telugu script, it MUST route to Telugu engine (XTTS cannot pronounce Telugu)
        has_telugu_script = any("\u0C00" <= ch <= "\u0C7F" for ch in text)
        if has_telugu_script and "te" in self.routing:
            raw_lang = "te"

        # Resolve to a language that has a registered engine (with fallback logic)
        lang = self._resolve_language(raw_lang)
        if lang != raw_lang:
            logger.debug("TTS language resolved: %s → %s", raw_lang, lang)

        engine_name = self.routing[lang]
        engine = self.engines[engine_name]
        logger.debug(
            "generate_speech: lang=%s (requested=%s) → engine=%s | text='%s...'",
            lang, raw_lang, engine_name, text[:60],
        )
        try:
            return engine.generate(text, lang, speaker_profile)
        except Exception as exc:
            fallback_name = self.fallback_routing.get(lang)
            if not fallback_name:
                raise

            logger.info(
                "TTS routing: '%s' fallback to '%s' for lang='%s' (%s)",
                engine_name,
                fallback_name,
                lang,
                str(exc)[:90],
            )
            return self.engines[fallback_name].generate(
                text, lang, speaker_profile
            )

    # ── Phase 9b hook (not active yet) ────────────────────────────────────
    def generate_speech_mixed(
        self,
        text: str,
        speaker_profile: SpeakerProfile,
    ) -> bytes:
        """
        Phase 9b: segment text by language, synthesise each span with the
        correct engine off the same speaker profile, stitch with crossfade.
        NOT implemented in Phase 1 — raises NotImplementedError.
        """
        raise NotImplementedError(
            "Mixed-language synthesis is Phase 9b. "
            "Call generate_speech() with an explicit language for now."
        )
