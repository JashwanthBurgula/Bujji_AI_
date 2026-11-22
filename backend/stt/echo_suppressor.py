"""
stt/echo_suppressor.py -- Half-duplex microphone buffer muting & gating coordinator.

Phase 4A deliverable:
Prevents acoustic feedback loops by muting/gating the microphone during speech playback:
  1. During active TTS playback, an atomic muting flag is engaged.
  2. Incoming microphone frames in PushToTalkRecorder and SilenceBasedRecorder callbacks
     are gated/dropped in real-time.
  3. A post-playback acoustic settling delay (default 100ms) allows room reflections
     and speaker decay to subside before the microphone re-arms.

IMPORTANT TERMINOLOGY DISTINCTION:
  This mechanism is half-duplex buffer muting / gating. It is NOT full acoustic echo
  cancellation (AEC) — no DSP adaptive filter or frequency-domain echo canceller
  (e.g., WebRTC AEC3) is run on full-duplex simultaneous mic/speaker streams.
  Testing with synthetic PCM audio arrays confirms buffer gating behavior only;
  physical microphone and room speaker acoustic behavior requires live human testing.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from typing import Generator, Optional

logger = logging.getLogger("bujji.stt.echo_suppressor")


class EchoSuppressor:
    """
    Thread-safe coordinator for half-duplex microphone buffer muting and gating.
    Gates incoming audio stream callbacks while TTS playback is active and enforces
    an acoustic settle delay before re-arming the microphone.
    """

    def __init__(self, settle_delay_s: float = 0.10) -> None:
        self.settle_delay_s = settle_delay_s
        self._is_muted = threading.Event()
        self._lock = threading.Lock()
        self._suppress_count = 0

    @property
    def is_muted(self) -> bool:
        """Returns True if microphone input should currently be muted/discarded."""
        return self._is_muted.is_set()

    def mute(self) -> None:
        """Engage microphone muting immediately."""
        with self._lock:
            self._suppress_count += 1
            self._is_muted.set()
        logger.debug("[EchoSuppressor] Microphone muted (active count=%d)", self._suppress_count)

    def unmute(self) -> None:
        """
        Disengage microphone muting after allowing acoustic settle time.
        """
        with self._lock:
            if self._suppress_count > 0:
                self._suppress_count -= 1
            if self._suppress_count == 0:
                # Acoustic settle delay for room reverberation decay
                if self.settle_delay_s > 0:
                    time.sleep(self.settle_delay_s)
                self._is_muted.clear()
        logger.debug("[EchoSuppressor] Microphone unmuted (active count=%d)", self._suppress_count)

    @contextmanager
    def suppress(self) -> Generator[None, None, None]:
        """
        Context manager to wrap active TTS audio playback.
        Ensures microphone is muted before playback starts and unmuted
        only after playback completes and acoustic reflections decay.
        """
        self.mute()
        try:
            yield
        finally:
            self.unmute()


# Global singleton coordinator
echo_suppressor = EchoSuppressor()
