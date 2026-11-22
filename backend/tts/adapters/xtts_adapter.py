"""
tts/adapters/xtts_adapter.py — XTTSEngine: adapter for XTTS-v2 via coqui-tts.

IMPORTANT: This is the ONLY file in the entire backend that may import
from TTS.api (coqui-tts). If you see `from TTS.api import TTS` anywhere
outside this file, that is a Part A violation.

Known pitfalls handled here:
  - Use `coqui-tts` (not `TTS==0.22.0`) — same import path, no conflicts.
  - PyTorch 2.6+ changed torch.load default to weights_only=True, which
    breaks XTTS checkpoint loading. We patch torch.load before model load
    and restore it immediately after (scoped patch, not a global change).
  - Language codes: XTTS uses its own set. We maintain LANGUAGE_CODES
    explicitly — never assume ISO 639-1 codes are universal.
  - Telugu is NOT supported by XTTS-v2 no matter what. If asked for 'te',
    we raise ValueError loudly (the TTSManager would catch this earlier,
    but defence in depth).
"""

from __future__ import annotations

import io
import logging
import os
import tempfile
import wave
from pathlib import Path
from typing import List, Optional

# env_setup MUST already have been imported before this module is loaded.
# The import below is a guard — if env_setup hasn't run, HF_HOME etc.
# won't be set and models will land on C:\.
import env_setup  # noqa: F401  — side-effect import, sets env vars

from tts.engine import SpeakerProfile, TTSEngine

logger = logging.getLogger(__name__)


class XTTSEngine(TTSEngine):
    """
    XTTS-v2 adapter via coqui-tts.

    Supported languages (17 total):
      en, es, fr, de, it, pt, pl, tr, ru, nl, cs, ar, zh-cn, ja, hu, ko, hi

    Telugu ('te') is NOT supported by XTTS-v2.
    Telugu is handled by EdgeTTSEngine (te-IN-MohanNeural / te-IN-ShrutiNeural).
    """

    # Explicit mapping: caller's BCP-47 → XTTS's internal language string.
    # Keys are what TTSManager passes in; values are what we hand to TTS().
    LANGUAGE_CODES: dict[str, str] = {
        "en":    "en",
        "es":    "es",
        "fr":    "fr",
        "de":    "de",
        "it":    "it",
        "pt":    "pt",
        "pl":    "pl",
        "tr":    "tr",
        "ru":    "ru",
        "nl":    "nl",
        "cs":    "cs",
        "ar":    "ar",
        "zh-cn": "zh-cn",
        "zh":    "zh-cn",   # alias
        "ja":    "ja",
        "hu":    "hu",
        "ko":    "ko",
        "hi":    "hi",
    }

    _SUPPORTED = list(LANGUAGE_CODES.keys())

    def __init__(
        self,
        model_name: str = "tts_models/multilingual/multi-dataset/xtts_v2",
        gpu: bool = False,
    ):
        self._model_name = model_name
        self._gpu = gpu
        self._tts = None          # lazy-loaded on first generate() call
        self._loaded_speaker: Optional[str] = None  # cache key for last speaker

        logger.info(
            "XTTSEngine created (lazy load). model=%s gpu=%s", model_name, gpu
        )

    @property
    def supported_languages(self) -> List[str]:
        return self._SUPPORTED

    def _ensure_loaded(self):
        """Load the XTTS model on first use (heavy — ~2 GB download on first run)."""
        if self._tts is not None:
            return

        logger.info("Loading XTTS-v2 model — first use, may take a moment...")

        # ── Pitfall #2 fix: patch torch.load before coqui-tts loads checkpoint ──
        import torch
        _original_torch_load = torch.load

        def _patched_load(*args, **kwargs):
            kwargs.setdefault("weights_only", False)
            return _original_torch_load(*args, **kwargs)

        torch.load = _patched_load
        try:
            # This is the ONLY place in the entire backend that imports TTS.api.
            from TTS.api import TTS as CoquiTTS  # noqa: PLC0415

            self._tts = CoquiTTS(self._model_name, gpu=self._gpu)
            logger.info("XTTS-v2 model loaded successfully.")
        finally:
            torch.load = _original_torch_load  # always restore

    def generate(self, text: str, language: str, speaker: SpeakerProfile) -> bytes:
        """
        Synthesise text using XTTS-v2 voice cloning from the speaker's
        reference clips. Returns WAV bytes.
        """
        if not text or not text.strip():
            raise ValueError("XTTSEngine.generate(): text must not be empty.")

        internal_lang = self._map_language(language)   # raises if unsupported

        self._ensure_loaded()

        # Use valid reference clip(s). XTTS supports a single WAV or a list of WAV paths for multi-clip conditioning.
        valid_clips = [str(c) for c in speaker.reference_clips if Path(c).exists()]
        if not valid_clips:
            raise FileNotFoundError(
                f"SpeakerProfile '{speaker.name}': no valid reference clips exist: {speaker.reference_clips}"
            )
        ref_wav: str | list[str] = valid_clips if len(valid_clips) > 1 else valid_clips[0]

        # Write output to a temp file then read back as bytes.
        # (XTTS's API writes to a file path rather than returning bytes directly.)
        with tempfile.NamedTemporaryFile(
            suffix=".wav",
            dir=str(env_setup.TEMP_DIR),
            delete=False,
        ) as tmp:
            tmp_path = tmp.name

        try:
            logger.debug(
                "XTTSEngine.generate: lang=%s | speaker=%s | chars=%d | refs=%s",
                internal_lang, speaker.name, len(text), ref_wav,
            )

            self._tts.tts_to_file(
                text=text,
                speaker_wav=ref_wav,
                language=internal_lang,
                file_path=tmp_path,
            )
            with open(tmp_path, "rb") as f:
                wav_bytes = f.read()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        return wav_bytes
