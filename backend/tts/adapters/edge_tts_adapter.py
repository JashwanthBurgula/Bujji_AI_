"""
tts/adapters/edge_tts_adapter.py — EdgeTTSEngine: Microsoft Edge Neural TTS.

Used for languages that XTTS-v2 cannot handle natively (primarily Telugu).

Why EdgeTTS for Telugu?
  XTTS-v2 only supports: en, es, fr, de, it, pt, pl, tr, ru, nl, cs, ar,
  zh-cn, ja, hu, ko, hi. Telugu ('te') is NOT in that list.
  Microsoft Edge Neural TTS has two high-quality Telugu voices:
    te-IN-MohanNeural   — male, clear, natural
    te-IN-ShrutiNeural  — female, warm, expressive

Audio pipeline:
  edge-tts WebSocket → MP3 bytes → soundfile (libsndfile 1.2+/mpg123) → WAV bytes
  soundfile 0.12.1 on Windows ships with libsndfile 1.2.0 which bundles
  mpg123, so MP3 → WAV conversion is zero-dependency.

Requires internet for TTS synthesis. No API key. Completely free.
Install: pip install edge-tts

Config (optional .env keys):
  BUJJI_TE_VOICE   — Edge TTS voice for Telugu (default: te-IN-MohanNeural)
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import io
import logging
import os
import tempfile
from typing import Dict, List, Optional

import env_setup  # noqa: F401  — sets HF_HOME etc.

from tts.engine import SpeakerProfile, TTSEngine

logger = logging.getLogger(__name__)


# Voice selection per BCP-47 language code.
# Change BUJJI_TE_VOICE in .env to switch between male/female Telugu.
_DEFAULT_VOICE: Dict[str, str] = {
    "te": os.environ.get("BUJJI_TE_VOICE", "te-IN-MohanNeural"),
    "hi": "hi-IN-MadhurNeural",
    "en": os.environ.get("BUJJI_EN_VOICE", "en-IN-NeerjaNeural"),
}


class EdgeTTSEngine(TTSEngine):
    """
    Microsoft Edge Neural TTS adapter.

    Supports Telugu (te), Hindi (hi), English (en) and can be extended to
    any language that Microsoft offers a neural voice for.

    This engine does NOT do voice cloning — it uses Microsoft's pre-trained
    neural voices. Voice quality is excellent for Indian languages.

    Audio format contract:
        generate() returns 16-bit PCM WAV bytes (same format as XTTSEngine).
    """

    # BCP-47 → Microsoft Edge voice name
    LANGUAGE_CODES: Dict[str, str] = dict(_DEFAULT_VOICE)

    _SUPPORTED: List[str] = list(_DEFAULT_VOICE.keys())

    def __init__(self, voice_override: Optional[str] = None):
        """
        Parameters
        ----------
        voice_override:
            Force a specific voice name regardless of requested language.
            Useful for testing individual voices.
        """
        self._voice_override = voice_override
        # Refresh voice map from env at construction time so .env changes
        # take effect on restart without code changes.
        self.LANGUAGE_CODES = {
            "te": os.environ.get("BUJJI_TE_VOICE", "te-IN-MohanNeural"),
            "hi": "hi-IN-MadhurNeural",
            "en": os.environ.get("BUJJI_EN_VOICE", "en-IN-NeerjaNeural"),
        }
        self._SUPPORTED = list(self.LANGUAGE_CODES.keys())
        logger.info(
            "EdgeTTSEngine ready. Telugu voice: %s | All: %s",
            self.LANGUAGE_CODES.get("te"),
            self._SUPPORTED,
        )
        self._verify_edge_tts_import()

    @property
    def supported_languages(self) -> List[str]:
        return self._SUPPORTED

    def _verify_edge_tts_import(self) -> None:
        """Check edge-tts is installed — fail fast at startup, not first use."""
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            raise RuntimeError(
                "edge-tts is not installed. Run:\n"
                "  pip install edge-tts\n"
                "Then restart Bujji."
            )

    def generate(self, text: str, language: str, speaker: SpeakerProfile) -> bytes:
        """
        Synthesise text using Microsoft Edge Neural TTS.

        Parameters
        ----------
        text:     The text to synthesise (Telugu / English / etc.).
        language: BCP-47 code ('te', 'en', 'hi').
        speaker:  Ignored — EdgeTTS uses fixed neural voices (no voice cloning).

        Returns
        -------
        bytes: 16-bit PCM WAV audio data.
        """
        if not text or not text.strip():
            raise ValueError("EdgeTTSEngine.generate(): text must not be empty.")

        voice = self._voice_override or self.LANGUAGE_CODES.get(language, "te-IN-MohanNeural")
        logger.info(
            "EdgeTTS: lang=%s voice=%s chars=%d text=%r...",
            language, voice, len(text), text[:60],
        )

        # Run async synthesis in an isolated worker thread to prevent event loop collisions
        # (e.g. when Playwright or another framework has an active loop on this thread).
        def _run_isolated() -> bytes:
            return asyncio.run(self._async_synthesize(text, voice))

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                return executor.submit(_run_isolated).result()
        except Exception as exc:
            logger.error("EdgeTTS synthesis error: %s", exc)
            raise

    async def _async_synthesize(self, text: str, voice: str) -> bytes:
        """
        Stream audio from Microsoft Edge TTS WebSocket API.
        Returns MP3 bytes from the stream, then converts to WAV.
        """
        import edge_tts

        communicate = edge_tts.Communicate(text, voice)

        audio_chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_chunks.append(chunk["data"])

        if not audio_chunks:
            raise RuntimeError(
                f"EdgeTTS returned no audio for voice={voice!r}. "
                "Check internet connection."
            )

        mp3_bytes = b"".join(audio_chunks)
        logger.debug("EdgeTTS: received %d MP3 bytes from stream", len(mp3_bytes))
        return self._mp3_to_wav(mp3_bytes)

    def _mp3_to_wav(self, mp3_bytes: bytes) -> bytes:
        """
        Convert MP3 bytes → 16-bit PCM WAV bytes.

        Tries multiple methods in order of preference:
          1. soundfile in-memory read (works if libsndfile 1.2+ w/ mpg123)
          2. soundfile temp-file read (same but with filesystem path)
          3. librosa + soundfile (librosa uses audioread/Windows MediaFoundation)
          4. pydub (if installed, requires ffmpeg)
          Raises RuntimeError if all methods fail.
        """
        import soundfile as sf
        import numpy as np

        # ── Method 1: soundfile BytesIO read (zero-copy, preferred) ──────────
        try:
            buf_in = io.BytesIO(mp3_bytes)
            data, sr = sf.read(buf_in, dtype="float32", always_2d=False)
            return self._numpy_to_wav(data, sr)
        except Exception as e1:
            logger.debug("EdgeTTS MP3→WAV method 1 (sf BytesIO) failed: %s", e1)

        # ── Method 2: soundfile via temp file ────────────────────────────────
        tmp_mp3 = None
        try:
            with tempfile.NamedTemporaryFile(
                suffix=".mp3", delete=False, dir=str(env_setup.TEMP_DIR)
            ) as f:
                f.write(mp3_bytes)
                tmp_mp3 = f.name
            data, sr = sf.read(tmp_mp3, dtype="float32", always_2d=False)
            return self._numpy_to_wav(data, sr)
        except Exception as e2:
            logger.debug("EdgeTTS MP3→WAV method 2 (sf file) failed: %s", e2)
        finally:
            if tmp_mp3:
                try:
                    os.unlink(tmp_mp3)
                except OSError:
                    pass

        # ── Method 3: librosa (uses Windows MediaFoundation on Win11) ────────
        tmp_mp3b = None
        try:
            import librosa

            with tempfile.NamedTemporaryFile(
                suffix=".mp3", delete=False, dir=str(env_setup.TEMP_DIR)
            ) as f:
                f.write(mp3_bytes)
                tmp_mp3b = f.name
            data, sr = librosa.load(tmp_mp3b, sr=None, mono=True, dtype=np.float32)
            return self._numpy_to_wav(data, sr)
        except Exception as e3:
            logger.debug("EdgeTTS MP3→WAV method 3 (librosa) failed: %s", e3)
        finally:
            if tmp_mp3b:
                try:
                    os.unlink(tmp_mp3b)
                except OSError:
                    pass

        # ── Method 4: pydub (if installed) ───────────────────────────────────
        try:
            from pydub import AudioSegment  # type: ignore

            audio = AudioSegment.from_mp3(io.BytesIO(mp3_bytes))
            wav_io = io.BytesIO()
            audio.export(wav_io, format="wav")
            wav_io.seek(0)
            logger.debug("EdgeTTS MP3→WAV via pydub OK")
            return wav_io.read()
        except Exception as e4:
            logger.debug("EdgeTTS MP3→WAV method 4 (pydub) failed: %s", e4)

        raise RuntimeError(
            "EdgeTTS: All MP3→WAV conversion methods failed.\n"
            "Possible fixes:\n"
            "  1. Update soundfile:  pip install --upgrade soundfile\n"
            "  2. Install pydub:     pip install pydub\n"
            "  3. Install ffmpeg:    https://ffmpeg.org/download.html\n"
        )

    @staticmethod
    def _numpy_to_wav(data: "np.ndarray", sr: int) -> bytes:  # type: ignore[name-defined]
        """Convert a numpy float32 audio array to 16-bit PCM WAV bytes."""
        import soundfile as sf
        import numpy as np

        # Ensure mono and correct dtype
        if data.ndim > 1:
            data = data.mean(axis=1)
        data = np.clip(data, -1.0, 1.0).astype(np.float32)

        buf_out = io.BytesIO()
        sf.write(buf_out, data, sr, format="WAV", subtype="PCM_16")
        buf_out.seek(0)
        wav_bytes = buf_out.read()
        logger.debug("EdgeTTS: WAV output %d bytes @ %d Hz", len(wav_bytes), sr)
        return wav_bytes
