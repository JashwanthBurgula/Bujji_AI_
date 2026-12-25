"""
stt/filters.py -- STT output filtering and post-processing.

Problems this solves:

1. Whisper hallucinations.
   When audio is silent, noisy, or very short, Whisper often outputs
   confident-looking text that is completely fabricated:
   - "Thank you for watching."
   - "Please like and subscribe."
   - A single period, comma, or ellipsis.
   - Random filler like "hmm", "uh", "you".
   - Chinese/Japanese/Arabic characters when audio is English.
   These all look like successful transcriptions but are garbage.

2. No-speech detection.
   Even with vad_filter=True, Whisper can output text for near-silence.
   We catch this with the no_speech_prob field from WhisperModel info,
   plus secondary checks (compression ratio, avg_logprob threshold).

3. Transcription cleanup.
   - Remove leading/trailing whitespace and punctuation artefacts.
   - Collapse multiple spaces.
   - Remove filler words if requested.

4. Language detection validation.
   - Flag unexpected language switches (e.g., detecting Chinese when
     we expected English or Telugu) as potential hallucinations.

These filters run AFTER Whisper, not during. They add no latency beyond
a few microseconds of string operations.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Set

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Hallucination signatures (curated from real Whisper outputs)
# ---------------------------------------------------------------------------

# Exact phrases that Whisper commonly hallucinates when audio is near-silence,
# background noise, or contains only non-speech sounds.
_HALLUCINATION_PHRASES: Set[str] = {
    "thank you for watching",
    "thanks for watching",
    "please like and subscribe",
    "like and subscribe",
    "please subscribe",
    "subscribe to my channel",
    "subscribe",
    "thanks for listening",
    "thank you for listening",
    "don't forget to subscribe",
    "click the bell",
    "hit the bell",
    "see you next time",
    "see you in the next video",
    "in the next video",
    "www.",
    ".com",
    ".net",
    ".org",
    "subtitles by",
    "subtitles from",
    "transcribed by",
    "captions by",
    "amara.org",
    "♪",
    "♫",
    "[music]",
    "[applause]",
    "[laughter]",
    "[noise]",
    "[silence]",
    "[blank_audio]",
}

# Single tokens that are almost always hallucinations when they appear alone
_HALLUCINATION_SINGLE_TOKENS: Set[str] = {
    "you", "the", "a", "i", ".", ",", "!", "?", "...", "…",
    "hmm", "hm", "uh", "um", "ah", "oh", "er",
    "okay", "ok",
}

# Unicode script ranges used to detect unexpected script (hallucination signal)
_CJK_RANGES = [
    (0x4E00, 0x9FFF),   # CJK Unified Ideographs
    (0x3040, 0x309F),   # Hiragana
    (0x30A0, 0x30FF),   # Katakana
    (0xAC00, 0xD7AF),   # Korean Hangul syllables
    (0x0600, 0x06FF),   # Arabic
    (0x0900, 0x097F),   # Devanagari (Hindi)
]


def _has_unexpected_cjk(text: str, expected_scripts: Optional[Set[str]] = None) -> bool:
    """Return True if text contains CJK/Arabic when we expected Latin/Telugu."""
    if expected_scripts and "cjk" in expected_scripts:
        return False  # CJK is expected
    for ch in text:
        cp = ord(ch)
        if any(lo <= cp <= hi for lo, hi in _CJK_RANGES):
            return True
    return False


def _compression_ratio(text: str) -> float:
    """
    Measure repetitiveness of a string via a simple compression ratio proxy.

    High compression ratio = lots of repeated content = likely hallucination.
    Whisper's threshold for its own internal repetition check is ~2.4.
    We use it as an additional signal here on the final text output.
    """
    if not text:
        return 0.0
    import zlib
    compressed = zlib.compress(text.encode())
    return len(text) / max(1, len(compressed))


# ---------------------------------------------------------------------------
# Filter result
# ---------------------------------------------------------------------------

@dataclass
class FilterResult:
    """
    Output of the hallucination/quality filter.

    text:          Cleaned text if accepted, empty string if rejected.
    accepted:      False means the transcription should be discarded.
    rejection_reason: Human-readable explanation if rejected.
    language:      Detected language code (e.g. "en", "te").
    confidence:    avg_logprob mapped to 0-1 range. Higher is better.
    """
    text:             str
    accepted:         bool
    rejection_reason: str  = ""
    language:         str  = "en"
    confidence:       float = 0.0
    no_speech_prob:   float = 0.0


# ---------------------------------------------------------------------------
# TranscriptionFilter
# ---------------------------------------------------------------------------

class TranscriptionFilter:
    """
    Apply quality checks and cleanup to a raw Whisper transcription.

    Parameters
    ----------
    confidence_threshold:
        Minimum avg_logprob-derived confidence (0.0-1.0) to accept.
        Typical good transcriptions score > 0.4. Below 0.2 is suspect.
    no_speech_threshold:
        Maximum no_speech_prob to accept. 0.6 = reject if Whisper itself
        thinks 60%+ probability this is not speech.
    min_chars:
        Minimum character count for a valid transcription. Rejects
        single-character outputs like "." or "A".
    max_compression_ratio:
        Reject transcriptions with high repetition (see _compression_ratio).
    expected_languages:
        Set of language codes to accept. Others are flagged as suspicious.
        If None, any language is accepted.
    """

    def __init__(
        self,
        confidence_threshold: float   = 0.20,
        no_speech_threshold:  float   = 0.60,
        min_chars:            int     = 3,
        max_compression_ratio: float  = 2.8,
        expected_languages:   Optional[Set[str]] = None,
    ):
        self.confidence_threshold  = confidence_threshold
        self.no_speech_threshold   = no_speech_threshold
        self.min_chars             = min_chars
        self.max_compression_ratio = max_compression_ratio
        self.expected_languages    = expected_languages or {"en", "te"}

    def filter(
        self,
        raw_text:      str,
        language:      str   = "en",
        avg_logprob:   float = 0.0,
        no_speech_prob: float = 0.0,
        audio_duration_s: float = 0.0,
    ) -> FilterResult:
        """
        Evaluate a raw Whisper transcription.

        Parameters
        ----------
        raw_text:         The joined text from all Whisper segments.
        language:         Language code detected/pinned by Whisper.
        avg_logprob:      Average log probability across segments.
                          Values closer to 0 are better; -1 and below is poor.
        no_speech_prob:   Whisper's estimate that the audio contains no speech.
        audio_duration_s: Duration of the source audio clip.

        Returns
        -------
        FilterResult
        """
        # Step 1: Basic cleanup
        text = self._clean_text(raw_text)

        # Map avg_logprob to a 0-1 confidence score
        # avg_logprob of 0.0 -> confidence ~1.0; -2.0 -> ~0.0
        confidence = float(min(1.0, max(0.0, 1.0 + avg_logprob / 2.0)))

        base_result = FilterResult(
            text=text, accepted=False,
            language=language, confidence=confidence,
            no_speech_prob=no_speech_prob,
        )

        # Step 2: Empty check
        if not text:
            base_result.rejection_reason = "empty transcription"
            logger.debug("STT rejected: empty")
            return base_result

        # Step 3: Minimum length
        if len(text) < self.min_chars:
            base_result.rejection_reason = f"too short ({len(text)} chars)"
            logger.debug("STT rejected: too short — '%s'", text)
            return base_result

        # Step 4: Whisper no-speech probability
        # If confidence is solid (>= 0.40) and we transcribed multiple words (or a short
        # confirmation/control word like 'Yes.', 'No.', 'Stop.', 'Continue.'), allow tolerance
        # up to 0.80 so brief replies after prompts are never silently dropped.
        effective_no_speech_threshold = self.no_speech_threshold
        stripped_tok = re.sub(r"[.,!?;:]+", "", text.strip().lower())
        word_count = len(stripped_tok.split())
        _short_confirm_tokens = {
            "yes", "yeah", "yep", "yup", "sure", "no", "nope",
            "stop", "wait", "cancel", "pause", "continue", "resume",
            "avunu", "kaadu", "aapu", "raddhu",
        }
        if confidence >= 0.40 and (word_count >= 2 or stripped_tok in _short_confirm_tokens):
            effective_no_speech_threshold = max(effective_no_speech_threshold, 0.80)

        if no_speech_prob > effective_no_speech_threshold:
            base_result.rejection_reason = (
                f"no_speech_prob={no_speech_prob:.2f} > threshold {effective_no_speech_threshold:.2f}"
            )
            logger.debug("STT rejected: no speech detected (prob=%.2f)", no_speech_prob)
            return base_result

        # Step 5: Confidence threshold
        if confidence < self.confidence_threshold:
            base_result.rejection_reason = (
                f"confidence={confidence:.2f} < threshold {self.confidence_threshold}"
            )
            logger.debug("STT rejected: low confidence %.2f — '%s'", confidence, text[:60])
            return base_result

        # Step 6: Known hallucination phrases
        text_lower = text.lower().strip()
        for phrase in _HALLUCINATION_PHRASES:
            if phrase in text_lower:
                base_result.rejection_reason = f"hallucination phrase: '{phrase}'"
                logger.info("STT rejected: hallucination — '%s'", text)
                return base_result

        # Step 7: Single-token hallucination check
        words = text_lower.split()
        if len(words) == 1 and words[0] in _HALLUCINATION_SINGLE_TOKENS:
            base_result.rejection_reason = f"single-token hallucination: '{words[0]}'"
            logger.info("STT rejected: single token hallucination — '%s'", text)
            return base_result

        # Step 8: Impossible transcription speed (> 10 wps suggests hallucination)
        if audio_duration_s > 0:
            wps = len(words) / audio_duration_s
            if wps > 10.0:
                base_result.rejection_reason = f"impossible WPS={wps:.1f} (likely hallucination)"
                logger.info("STT rejected: too many words per second %.1f", wps)
                return base_result

        # Step 9: Repetition check (high compression ratio)
        cr = _compression_ratio(text)
        if cr > self.max_compression_ratio:
            base_result.rejection_reason = f"high repetition (ratio={cr:.2f})"
            logger.info("STT rejected: repetitive text ratio=%.2f — '%s'", cr, text[:80])
            return base_result

        # Step 10: Unexpected script check
        if _has_unexpected_cjk(text):
            base_result.rejection_reason = "unexpected CJK/Arabic characters"
            logger.info("STT rejected: unexpected script in '%s'", text[:60])
            return base_result

        # Step 11: Language check
        if language not in self.expected_languages:
            # If unexpected language has no Telugu characters and confidence is suspect, reject
            is_telugu = any("\u0C00" <= ch <= "\u0C7F" for ch in text)
            if not is_telugu:
                base_result.rejection_reason = f"disallowed language '{language}'"
                logger.info("STT rejected: disallowed language '%s' for '%s'", language, text[:60])
                return base_result
            else:
                language = "te"

        base_result.language = language
        base_result.text     = text
        base_result.accepted = True
        logger.debug(
            "STT accepted: lang=%s conf=%.2f nosp=%.2f text='%s'",
            language, confidence, no_speech_prob, text[:80],
        )
        return base_result

    @staticmethod
    def _clean_text(text: str) -> str:
        """
        Normalise raw Whisper output.

        - Strip whitespace.
        - Remove leading/trailing punctuation clusters.
        - Collapse multiple spaces.
        - Remove Whisper's formatting tags like [BLANK_AUDIO], (Music), etc.
        - Normalise unicode (NFKC) to avoid invisible characters.
        """
        if not text:
            return ""

        # Unicode normalise
        text = unicodedata.normalize("NFKC", text)

        # Remove Whisper meta-tags
        text = re.sub(r"\[.*?\]", "", text)  # [BLANK_AUDIO], [Music], etc.
        text = re.sub(r"\(.*?\)", "", text)  # (Music), (Applause), etc.

        # Phonetic repair: Whisper commonly hallucinates "I am hendrik" / "I am hendri" when the user says "I am hungry"
        text = re.sub(r"\b(?:i(?:'m|\s+am|\s*am)\s+)(?:hendrik|hendri)\b", "I am hungry", text, flags=re.IGNORECASE)

        # Phonetic name repair: Whisper transcribes "I am Jashwanth" as "I am just short"
        text = re.sub(r"\b(?:i(?:'m|\s+am|\s*am)\s+|my\s+name\s+is\s+)(?:just\s+short|jaswant|jashwant|jaswanth|jashwath)\b", "I am Jashwanth", text, flags=re.IGNORECASE)

        # Collapse whitespace
        text = " ".join(text.split())

        # Strip leading/trailing punctuation that isn't part of speech
        text = text.strip(".,;:!?-–—…\"'")

        return text.strip()


# Module-level singleton with sensible defaults
default_filter = TranscriptionFilter()
