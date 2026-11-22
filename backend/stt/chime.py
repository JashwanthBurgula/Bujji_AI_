"""
stt/chime.py -- Activation and response chimes for audio feedback.

Bujji plays a short soft tone when it detects the wake word (activation chime)
and a different tone when it is done speaking (ready-to-listen chime).
This gives the user clear audio cues without needing to watch a screen.

Tones are generated on-the-fly from numpy — no audio files required.
"""

from __future__ import annotations

import logging
import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44100


def _make_tone(
    freq:       float,
    duration_s: float,
    amplitude:  float = 0.2,
    fade_ms:    int   = 15,
) -> np.ndarray:
    """Generate a short sine-wave tone with fade in/out to avoid clicks."""
    n       = int(SAMPLE_RATE * duration_s)
    t       = np.linspace(0, duration_s, n, endpoint=False, dtype=np.float32)
    wave    = np.sin(2 * np.pi * freq * t).astype(np.float32) * amplitude
    fade_n  = int(SAMPLE_RATE * fade_ms / 1000)
    if fade_n > 0 and 2 * fade_n < n:
        wave[:fade_n] *= np.linspace(0, 1, fade_n, dtype=np.float32)
        wave[-fade_n:] *= np.linspace(1, 0, fade_n, dtype=np.float32)
    return wave


# Pre-generated chimes
_ACTIVATION_CHIME: np.ndarray = np.concatenate([
    _make_tone(880, 0.09),    # A5 — short, crisp, attentive
    _make_tone(1174, 0.09),   # D6 — rising interval = "I'm listening"
])

_DONE_CHIME: np.ndarray = np.concatenate([
    _make_tone(1174, 0.07),
    _make_tone(880, 0.07),    # Falling = "done speaking"
])

_ERROR_CHIME: np.ndarray = _make_tone(220, 0.15, amplitude=0.15)  # Low A3 = error


def _safe_play(tone: np.ndarray, samplerate: int = SAMPLE_RATE, wait: bool = False) -> None:
    """Safely play a tone with sounddevice, catching any PortAudioError so Bujji never crashes."""
    try:
        sd.play(tone, samplerate=samplerate)
        if wait:
            sd.wait()
    except Exception as exc:
        logger.debug("Chime playback suppressed: %s", exc)


def play_activation_chime():
    """Play the 'Bujji is now listening' chime and wait for playback to finish
    so the tone does not bleed into the microphone recording.
    """
    _safe_play(_ACTIVATION_CHIME, samplerate=SAMPLE_RATE, wait=True)


def play_done_chime():
    """Play the 'Bujji is done, back to listening' chime (non-blocking)."""
    _safe_play(_DONE_CHIME, samplerate=SAMPLE_RATE, wait=False)


def play_error_chime():
    """Play a subtle error sound."""
    _safe_play(_ERROR_CHIME, samplerate=SAMPLE_RATE, wait=True)
