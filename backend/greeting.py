"""
greeting.py -- Pre-rendered instant Siri-style wake greeting ("Yes Sir, how can I assist you?").

Generates and caches backend/assets/yes_sir.wav once via TTSManager.generate_speech()
so wake triggers play within ~100ms with zero synthesis stall and zero internet access.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Optional

from tts.engine import SpeakerProfile
from tts.manager import TTSManager

logger = logging.getLogger(__name__)

GREETING_TEXT = "Yes Sir, how can I assist you?"
DEFAULT_GREETING_PATH = Path(__file__).resolve().parent / "assets" / "yes_sir.wav"


def get_greeting_path(path: Optional[Path] = None) -> Path:
    """Resolve destination path for cached greeting WAV."""
    if path is not None:
        return Path(path)
    override = os.environ.get("BUJJI_GREETING_WAV", "").strip()
    return Path(override) if override else DEFAULT_GREETING_PATH


def _is_valid_wav(data: bytes) -> bool:
    return bool(data and len(data) > 44 and data[:4] == b"RIFF" and b"WAVE" in data[:16])


def _synthesize_greeting_bytes(
    tts_manager: TTSManager,
    speaker: SpeakerProfile,
) -> bytes:
    """
    Synthesize GREETING_TEXT strictly through TTSManager.generate_speech().
    Prefers offline local cloned voice ('xtts') when primary route is mother_voice
    so the pre-rendered asset always matches the user's voice sample and never needs internet.
    """
    routing = getattr(tts_manager, "routing", {}) or {}
    engines = getattr(tts_manager, "engines", {}) or {}

    if routing.get("en") == "mother_voice" and "xtts" in engines:
        try:
            offline_mgr = TTSManager(
                routing={"en": "xtts"},
                engines={"xtts": engines["xtts"]},
                default_language="en",
            )
            wav_bytes = offline_mgr.generate_speech(
                text=GREETING_TEXT,
                language="en",
                speaker_profile=speaker,
            )
            if _is_valid_wav(wav_bytes):
                return wav_bytes
        except Exception as exc:
            logger.warning("[Greeting] Local cloned XTTS synthesis note (%s); falling back to primary TTSManager.", exc)

    wav_bytes = tts_manager.generate_speech(
        text=GREETING_TEXT,
        language="en",
        speaker_profile=speaker,
    )
    if not _is_valid_wav(wav_bytes):
        raise RuntimeError("TTSManager returned invalid WAV bytes while synthesizing greeting.")
    return wav_bytes


def _trim_wav_silence(
    wav_bytes: bytes,
    *,
    lead_pad_s: float = 0.015,
    tail_pad_s: float = 0.040,
    fade_out_s: float = 0.010,
) -> bytes:
    """
    Trim leading/trailing dead silence from a synthesized WAV while keeping natural
    onset/decay and a short fade-out so playback ends crisply right after speech.
    """
    if not wav_bytes:
        return wav_bytes
    try:
        import io
        import numpy as np
        import soundfile as sf

        data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        if sr <= 0 or len(data) == 0:
            return wav_bytes

        amp = np.max(np.abs(data), axis=1) if data.ndim > 1 else np.abs(data)
        peak = float(np.max(amp))
        if peak < 1e-4:
            return wav_bytes

        thresh = max(peak * 0.02, 0.01)
        active = np.flatnonzero(amp >= thresh)
        if active.size == 0:
            return wav_bytes

        start = max(0, int(active[0]) - int(sr * lead_pad_s))
        end = min(len(data), int(active[-1]) + int(sr * tail_pad_s))
        if end - start < int(sr * 0.35):
            return wav_bytes

        trimmed = data[start:end].copy()
        fade_samples = min(int(sr * fade_out_s), max(0, len(trimmed) // 4))
        if fade_samples > 1:
            ramp = np.linspace(1.0, 0.0, fade_samples, dtype=np.float32)
            if trimmed.ndim > 1:
                trimmed[-fade_samples:] *= ramp[:, None]
            else:
                trimmed[-fade_samples:] *= ramp

        out = io.BytesIO()
        sf.write(out, trimmed, sr, format="WAV", subtype="PCM_16")
        result = out.getvalue()
        return result if _is_valid_wav(result) else wav_bytes
    except Exception as exc:
        logger.debug("[Greeting] Trim skipped (%s); keeping original WAV", exc)
        return wav_bytes


def ensure_greeting_wav(
    tts_manager: TTSManager,
    speaker: SpeakerProfile,
    path: Optional[Path] = None,
    force: bool = False,
) -> Path:
    """
    Ensure cached greeting WAV exists on disk; synthesize once if missing or forced.
    """
    target = get_greeting_path(path)
    if not force and target.is_file():
        try:
            existing = target.read_bytes()
            if _is_valid_wav(existing):
                logger.debug("[Greeting] Using cached greeting WAV: %s (%d bytes)", target, len(existing))
                return target
        except OSError:
            pass

    target.parent.mkdir(parents=True, exist_ok=True)
    logger.info("[Greeting] Synthesizing pre-rendered greeting '%s' -> %s ...", GREETING_TEXT, target)
    raw_bytes = _synthesize_greeting_bytes(tts_manager, speaker)
    wav_bytes = _trim_wav_silence(raw_bytes)
    if len(wav_bytes) < len(raw_bytes):
        logger.info("[Greeting] Trimmed trailing silence: %d -> %d bytes", len(raw_bytes), len(wav_bytes))

    tmp_path = target.with_suffix(".wav.tmp")
    tmp_path.write_bytes(wav_bytes)
    tmp_path.replace(target)
    logger.info("[Greeting] Saved greeting WAV (%d bytes) to %s", len(wav_bytes), target)
    return target


def load_greeting_bytes(path: Optional[Path] = None) -> Optional[bytes]:
    """Read cached greeting WAV into memory for instant wake playback."""
    target = get_greeting_path(path)
    if not target.is_file():
        return None
    try:
        data = target.read_bytes()
        return data if _is_valid_wav(data) else None
    except OSError as exc:
        logger.warning("[Greeting] Failed to read %s: %s", target, exc)
        return None


def play_greeting(
    wav_bytes: Optional[bytes] = None,
    play_fn: Optional[Callable[[bytes], None]] = None,
    path: Optional[Path] = None,
) -> bool:
    """
    Play pre-rendered greeting WAV cleanly. Returns True if played, False if missing.
    """
    audio_bytes = wav_bytes if _is_valid_wav(wav_bytes or b"") else load_greeting_bytes(path)
    if not audio_bytes:
        logger.warning("[Greeting] Greeting WAV unavailable; skipping spoken greeting.")
        return False

    if play_fn is not None:
        play_fn(audio_bytes)
        return True

    import io
    import sounddevice as sd
    import soundfile as sf
    from stt.echo_suppressor import echo_suppressor

    with echo_suppressor.suppress():
        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
        sd.play(data, samplerate=sr)
        sd.wait()
    return True
