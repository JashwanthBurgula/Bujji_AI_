"""
tts/engine.py — Abstract TTSEngine interface.

RULE: Nothing outside the tts/ package may import from this module
to branch on engine type. The TTSManager is the only consumer.

Every engine adapter must implement TTSEngine and nothing else.
Engine-specific concepts (embeddings, checkpoints, sample-rate quirks)
must NOT leak past the adapter's generate() method boundary.
"""

from __future__ import annotations
import io
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


@dataclass
class SpeakerProfile:
    """
    Stores raw reference audio paths, independent of engine and language.

    Each engine adapter derives its own internal embedding from these
    clips on demand. A Telugu-only recording can therefore power both
    Telugu and English output without the speaker needing to re-record.
    """
    name: str                          # e.g. "mother", "self", "default"
    reference_clips: List[Path]        # one or more WAV files, ≥10 s total recommended
    preferred_language: str = "en"     # hint only — adapters must honour requested lang

    def __post_init__(self):
        self.reference_clips = [Path(p) for p in self.reference_clips]
        missing = [p for p in self.reference_clips if not p.exists()]
        if missing:
            raise FileNotFoundError(
                f"SpeakerProfile '{self.name}': reference clip(s) not found: {missing}"
            )


class TTSEngine(ABC):
    """
    Abstract base for all TTS engine adapters.

    Contract:
      - generate() receives plain text (single-language span), a BCP-47
        language code from the engine's own supported set, and a
        SpeakerProfile with raw audio clips.
      - generate() returns raw PCM/WAV bytes, 16 kHz mono preferred.
      - Adapters must NOT let engine-specific concepts (checkpoints,
        embeddings, model paths) leak past this boundary.
      - Adapters must maintain an explicit language-code mapping table
        (LANGUAGE_CODES dict) because codes differ across libraries.
    """

    # Subclasses declare their BCP-47 language codes (using the engine's
    # own naming convention for languages that differ from ISO 639-1).
    LANGUAGE_CODES: dict[str, str] = {}   # e.g. {"en": "en", "zh": "zh-cn"}

    @property
    @abstractmethod
    def supported_languages(self) -> List[str]:
        """Return list of BCP-47 language tags this engine supports."""
        ...

    @abstractmethod
    def generate(self, text: str, language: str, speaker: SpeakerProfile) -> bytes:
        """
        Synthesize text in the given language using the speaker's voice.

        Parameters
        ----------
        text:     The text to synthesise (single-language span, already segmented).
        language: BCP-47 code from the CALLER's perspective (e.g. "en", "te").
                  The adapter translates to its own internal code via LANGUAGE_CODES.
        speaker:  SpeakerProfile with raw reference audio paths.

        Returns
        -------
        bytes: WAV audio data.

        Raises
        ------
        ValueError:  language not in supported_languages.
        RuntimeError: synthesis failed for any engine-internal reason.
        """
        ...

    def _map_language(self, language: str) -> str:
        """Translate caller's BCP-47 code to this engine's internal code."""
        if language not in self.supported_languages:
            raise ValueError(
                f"[{self.__class__.__name__}] Language '{language}' is not supported. "
                f"Supported: {self.supported_languages}"
            )
        return self.LANGUAGE_CODES.get(language, language)
