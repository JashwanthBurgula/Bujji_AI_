"""
stt/recorder.py -- Audio recorder with real-time VU meter display.

Phase 2 recording: Enter to start, Enter to stop (same as Phase 1),
but now with:
  - Real-time ASCII VU meter so you can see the microphone is picking up audio.
  - Energy monitoring to detect and log very quiet recordings.
  - Maximum recording time guard (configurable).
  - Minimum recording time guard (prevents sub-0.3s clips from hitting Whisper).
  - Multi-device support (list available devices, pick by name or index).

Phase 3 will replace the Enter-based stop with silence-based auto-stop
triggered after wake-word detection. This module will remain as the
foundation; Phase 3 just changes when recording stops.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Optional

import numpy as np
import sounddevice as sd

from stt.vad import EnergyVAD, default_vad
from stt.echo_suppressor import echo_suppressor

import collections
from stt.config import get_stt_config

logger = logging.getLogger(__name__)

# Default recording parameters (Whisper wants 16 kHz mono float32)
DEFAULT_SR       = 16000
DEFAULT_CHANNELS = 1
DEFAULT_DTYPE    = "float32"

# VU meter settings
VU_WIDTH         = 40   # characters wide
VU_UPDATE_HZ     = 20   # times per second to refresh
VU_QUIET_DB      = -60.0
VU_LOUD_DB       = -6.0   # clipping warning above this


def list_input_devices() -> list[dict]:
    """Return a list of available audio input devices."""
    devices = sd.query_devices()
    inputs = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] > 0:
            inputs.append({"index": i, "name": d["name"], "sr": int(d["default_samplerate"])})
    return inputs


def _db_to_bar(db: float, width: int = VU_WIDTH) -> str:
    """Convert a dBFS value to an ASCII bar string."""
    # Map [VU_QUIET_DB, VU_LOUD_DB] -> [0, width]
    pct = (db - VU_QUIET_DB) / (VU_LOUD_DB - VU_QUIET_DB)
    pct = max(0.0, min(1.0, pct))
    filled = int(pct * width)
    bar = "█" * filled + "░" * (width - filled)
    level_str = f"{db:+.1f}dBFS"
    if db > VU_LOUD_DB:
        return f"[{bar}] {level_str} ⚠ CLIP"
    return f"[{bar}] {level_str}"


class PushToTalkRecorder:
    """
    Press Enter to start recording, press Enter again to stop.
    Includes rolling pre-roll buffer (300ms) and post-roll recording (300ms)
    so fast speech starts and word endings are not clipped.

    Displays a real-time VU meter in the terminal while recording.
    """

    def __init__(
        self,
        sample_rate:    int   = DEFAULT_SR,
        channels:       int   = DEFAULT_CHANNELS,
        max_duration_s: float = 30.0,
        min_duration_s: float = 0.3,
        pre_roll_ms:    Optional[int] = None,
        post_roll_ms:   Optional[int] = None,
        device:         Optional[int | str] = None,
        vad:            EnergyVAD = None,
    ):
        cfg = get_stt_config()
        self.sample_rate    = sample_rate
        self.channels       = channels
        self.max_duration_s = max_duration_s
        self.min_duration_s = min_duration_s
        self.pre_roll_ms    = pre_roll_ms if pre_roll_ms is not None else cfg.pre_roll_ms
        self.post_roll_ms   = post_roll_ms if post_roll_ms is not None else cfg.post_roll_ms
        self.device         = device
        self._vad           = vad or default_vad

        self._chunks: list[np.ndarray] = []
        self._recording = False
        self._is_active = False
        self._stop_event = threading.Event()
        self._vu_thread: Optional[threading.Thread] = None
        self._current_rms_db: float = VU_QUIET_DB

    def record(self) -> Optional[np.ndarray]:
        """
        Run one push-to-talk recording session with pre-roll and post-roll buffers.
        """
        self._chunks.clear()
        self._stop_event.clear()
        self._recording = False
        self._is_active = False

        chunk_size = int(self.sample_rate * 0.05)  # 50ms chunks
        pre_roll_chunks_count = max(1, int(self.pre_roll_ms / 50))
        pre_roll_deque = collections.deque(maxlen=pre_roll_chunks_count)

        def _callback(indata, frames, time_info, status):
            if status:
                logger.debug("sounddevice callback status: %s", status)
            if echo_suppressor.is_muted:
                return
            chunk = indata.copy()
            if not self._is_active:
                pre_roll_deque.append(chunk)
            else:
                self._chunks.append(chunk)
            rms = float(np.sqrt(np.mean(chunk ** 2) + 1e-12))
            self._current_rms_db = 20.0 * np.log10(rms)

        print(f"\n{'─'*56}")
        print("  Press ENTER to start talking  (Enter again to stop)")
        print(f"{'─'*56}")

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=self.channels,
                dtype=DEFAULT_DTYPE,
                blocksize=chunk_size,
                device=self.device,
                callback=_callback,
            ):
                input()   # Wait for first Enter

                # User pressed Enter: activate recording and copy pre-roll buffer
                self._chunks = list(pre_roll_deque)
                self._is_active = True
                self._recording = True
                print("  🎙  Recording... (press ENTER to stop)")
                print()

                # Start VU meter display
                self._vu_thread = threading.Thread(target=self._vu_loop, daemon=True)
                self._vu_thread.start()

                # Deadline timer
                def _force_stop():
                    time.sleep(self.max_duration_s)
                    if self._recording:
                        logger.info("Max recording duration reached (%.1fs)", self.max_duration_s)
                        self._stop_event.set()

                deadline = threading.Thread(target=_force_stop, daemon=True)
                deadline.start()

                # Wait for second Enter OR forced stop
                stop_thread = threading.Thread(target=self._wait_for_enter)
                stop_thread.start()
                self._stop_event.wait()
                stop_thread.join(timeout=0.1)

                # Post-roll hangover: keep recording for post_roll_ms so word endings are captured
                if self.post_roll_ms > 0:
                    time.sleep(self.post_roll_ms / 1000.0)

        finally:
            self._recording = False
            self._is_active = False
            if self._vu_thread:
                self._vu_thread.join(timeout=0.5)
            # Clear the VU line
            sys.stdout.write("\r" + " " * 60 + "\r")
            sys.stdout.flush()

        # Concatenate and validate
        if not self._chunks:
            print("  No audio captured. Try again.")
            return None

        audio = np.concatenate(self._chunks, axis=0)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)  # stereo → mono

        duration_s = len(audio) / self.sample_rate
        logger.debug("Recorded %.2f seconds of raw audio.", duration_s)

        if duration_s < self.min_duration_s:
            print(f"  Recording too short ({duration_s:.1f}s). Please speak for longer.")
            return None

        # VAD check: warn if very quiet
        vad_result = self._vad.analyse(audio, self.sample_rate)
        if not vad_result.has_speech:
            logger.warning(
                "Recorded audio appears to contain no speech "
                "(speech_ratio=%.2f, RMS=%.1f dBFS). "
                "Check microphone or move to a quieter environment.",
                vad_result.speech_ratio,
                vad_result.rms_db,
            )
            print(f"  ⚠  Very quiet recording (RMS {vad_result.rms_db:.0f} dBFS). "
                  f"Check microphone level.")
        else:
            print(f"  ✓  {duration_s:.1f}s recorded  |  "
                  f"Speech {vad_result.speech_ratio*100:.0f}%  |  "
                  f"RMS {vad_result.rms_db:.0f} dBFS")

        return audio

    def _audio_callback(self, indata, frames, time_info, status):
        """sounddevice callback: collect audio chunks, update RMS for VU."""
        if status:
            logger.debug("sounddevice callback status: %s", status)
        chunk = indata.copy()
        self._chunks.append(chunk)
        rms = float(np.sqrt(np.mean(chunk ** 2) + 1e-12))
        self._current_rms_db = 20.0 * np.log10(rms)

    def _wait_for_enter(self):
        """Block until Enter key, then signal stop."""
        input()
        self._stop_event.set()

    def _vu_loop(self):
        """Update VU meter display at VU_UPDATE_HZ rate."""
        interval = 1.0 / VU_UPDATE_HZ
        while self._recording:
            bar = _db_to_bar(self._current_rms_db)
            sys.stdout.write(f"\r  {bar}  ")
            sys.stdout.flush()
            time.sleep(interval)


# Module-level singleton
default_recorder = PushToTalkRecorder()
