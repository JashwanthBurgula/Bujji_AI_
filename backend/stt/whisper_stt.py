"""
stt/whisper_stt.py -- Production-grade faster-whisper STT engine for Bujji.

Wraps the new WhisperTranscriber and STTConfig to provide backwards-compatible
access for existing callers while incorporating:
  1. 80 Hz high-pass filtering (scipy butter 4th order via SOS).
  2. Safe RMS gain boost and peak normalization to 0.90 (handles quiet speech).
  3. Tuned VAD settings (threshold 0.30, min_silence 500ms, speech_pad 400ms).
  4. Temperature fallback [0.0, 0.2, 0.4] and condition_on_previous_text=False.
  5. Vocabulary priming via initial_prompt and hotwords.
  6. Rapidfuzz fuzzy command resolution for contact and app targets.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

import numpy as np

from stt.config import STTConfig, get_stt_config
from stt.filters import TranscriptionFilter, default_filter
from stt.preprocess import AudioPreprocessor
from stt.resolver import FuzzyCommandResolver, get_command_resolver
from stt.transcriber import STTEngine, TranscriptionResult, WhisperTranscriber
from stt.vad import EnergyVAD, VADResult, default_vad

logger = logging.getLogger(__name__)

# Languages Bujji supports
ALLOWED_LANGUAGES: frozenset[str] = frozenset({"en", "te"})
LANGUAGE_FALLBACK: str = "en"


class WhisperSTT(STTEngine):
    """
    Backwards-compatible wrapper around WhisperTranscriber.
    Ensures that any existing callers continue to work seamlessly.
    """

    def __init__(
        self,
        model_size:           Optional[str] = None,
        device:               str   = "auto",
        compute_type:         str   = "auto",
        language:             Optional[str] = None,   # None = auto-detect, or 'en', 'te'
        beam_size:            int   = 5,
        confidence_threshold: float = 0.25,
        preprocessor:         Optional[AudioPreprocessor] = None,
        transcription_filter: Optional[TranscriptionFilter] = None,
        vad:                  Optional[EnergyVAD] = None,
        language_allowlist:   Optional[frozenset] = None,
        language_fallback:    str  = LANGUAGE_FALLBACK,
        vad_filter:           Optional[bool] = None,
        temperature:          Optional[Tuple[float, ...]] = None,
        initial_prompt:       Optional[str] = None,
    ):
        # Create configured transcriber
        cfg = get_stt_config()
        resolved_model = model_size or cfg.model_size
        self._model_size = resolved_model
        self._device = device
        self._compute_type = compute_type
        self._language = language
        self._beam_size = beam_size
        self._confidence_threshold = confidence_threshold
        self._preprocessor = preprocessor
        self._filter = transcription_filter or default_filter
        self._vad = vad or default_vad
        self._language_allowlist = language_allowlist or ALLOWED_LANGUAGES
        self._language_fallback = language_fallback

        if beam_size is not None:
            cfg.beam_size = beam_size
        if vad_filter is not None:
            cfg.vad_filter = vad_filter
        if temperature is not None:
            cfg.temperature = temperature
        if initial_prompt is not None:
            cfg.initial_prompt = initial_prompt

        self._transcriber = WhisperTranscriber(
            config=cfg,
            model_size=resolved_model,
            device=device,
            compute_type=compute_type,
            language=language,
        )

    @property
    def model_size(self) -> str:
        return self._transcriber.config.model_size

    def preload_async(self):
        """Warm the underlying Whisper model in a background daemon thread."""
        return self._transcriber.preload_async()

    def transcribe(
        self,
        audio: np.ndarray | str | Path,
        sample_rate: int = 16000,
        utterance_tag: Optional[str] = None,
    ) -> TranscriptionResult:
        """
        Universal transcribe entry point supporting numpy arrays and file paths.
        """
        if isinstance(audio, (str, Path)):
            return self.transcribe_file(audio)
        return self.transcribe_numpy(audio, sample_rate=sample_rate, utterance_tag=utterance_tag)

    def transcribe_numpy(
        self,
        audio:       np.ndarray,
        sample_rate: int = 16000,
        utterance_tag: Optional[str] = None,
    ) -> TranscriptionResult:
        """
        Transcribe raw audio from a numpy array with preprocessing,
        tuned decoding parameters, and fuzzy command resolution.
        """
        result = self._transcriber.transcribe_numpy(
            audio, sample_rate=sample_rate, utterance_tag=utterance_tag
        )

        # Enforce language allowlist policy & intelligent Telugu/English resolution
        text_lower = (result.text or "").lower()
        has_telugu_markers = any("\u0C00" <= ch <= "\u0C7F" for ch in result.text) or any(
            word in text_lower for word in [
                "namaskaram", "namaste", "namasthe", "ela", "unnaru", "unnav", "unnavu",
                "enti", "cheppu", "kavali", "chesi", "andi", "chudu", "babu", "amma",
                "meeting", "velthunnanu", "velthunna", "ravatledu", "eppudu", "ekkada",
                "bagunnara", "baagunnara", "samayam", "tedi", "eeroju", "cheppandi"
            ]
        )

        if has_telugu_markers:
            if result.language != "te":
                logger.info("Detected Telugu markers in text. Setting language to 'te' (was '%s')", result.language)
                result.language = "te"
        elif result.language and result.language not in self._language_allowlist:
            logger.info(
                "Remapping disallowed detected language '%s' to fallback '%s'",
                result.language,
                self._language_fallback,
            )
            result.language = self._language_fallback

        return result

    def transcribe_file(
        self,
        audio_path: str | Path,
    ) -> TranscriptionResult:
        """Transcribe an audio file from disk."""
        return self._transcriber.transcribe_file(audio_path)
