"""
stt/silence_detector.py -- Silence-based recording auto-stop.

Phase 3 primary deliverable. Replaces the Enter-key stop from Phases 1/2.

How it works:
  1. Audio streams in 80ms frames (matching openwakeword chunk size).
  2. EnergyVAD classifies each frame as speech or silence in real time.
  3. Recording waits for first speech frame (startup silence is discarded).
  4. Once speech begins, recording continues until N consecutive silent
     frames (configurable, default 1.5 s).
  5. A max_duration_s cap prevents runaway recordings.
  6. Returns the captured audio (speech + trailing silence pad) as a
     float32 numpy array ready for WhisperSTT.

Thread model:
  - sounddevice InputStream runs its callback on a C-level audio thread.
  - The callback writes chunks into a thread-safe queue.Queue.
  - The main (caller) thread reads from the queue and runs VAD.
  - No shared mutable state; no locks needed beyond the queue.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Callable, Optional

import numpy as np
import sounddevice as sd

from stt.vad import EnergyVAD, default_vad
from stt.echo_suppressor import echo_suppressor

logger = logging.getLogger(__name__)

# Audio chunk size: 80 ms at 16 kHz = 1280 samples.
# Matches openwakeword's required chunk size so the same stream can be
# shared between WakeWordDetector and SilenceBasedRecorder.
CHUNK_SAMPLES = 1280
SAMPLE_RATE   = 16000
CHUNK_DURATION_S = CHUNK_SAMPLES / SAMPLE_RATE   # 0.08 s


class SilenceBasedRecorder:
    """
    Record audio from the microphone and stop automatically when the
    speaker falls silent.

    Parameters
    ----------
    sample_rate:
        Audio sample rate. Must be 16000 (Whisper + openwakeword requirement).
    silence_duration_s:
        Stop recording after this many seconds of continuous silence
        following the first detected speech frame.
        Default 1.5 s — comfortable for natural speech pauses.
    max_duration_s:
        Hard cap. If the user speaks for this long without pausing,
        recording stops and the audio is returned regardless.
    min_speech_s:
        Minimum speech duration. If the user stops speaking before this
        threshold, recording continues (prevents premature stop on very
        short utterances). Default 0.4 s.
    pre_roll_frames:
        Number of frames to keep from *before* speech was detected.
        Prevents clipping the first syllable of an utterance.
        Default 4 frames = 320 ms.
    vad:
        EnergyVAD instance (default: default_vad).
    device:
        sounddevice device index or name (None = system default).
    """

    def __init__(
        self,
        sample_rate:         int   = SAMPLE_RATE,
        silence_duration_s:  float = 0.60,
        max_duration_s:      float = 15.0,
        min_speech_s:        float = 0.35,
        pre_roll_frames:     int   = 6,
        no_speech_timeout_s: float = 10.0,
        vad:                 EnergyVAD = None,
        device:              Optional[int | str] = None,
    ):
        self.sample_rate         = sample_rate
        self.silence_duration_s  = silence_duration_s
        self.max_duration_s      = max_duration_s
        self.min_speech_s        = min_speech_s
        self.pre_roll_frames     = pre_roll_frames
        self.no_speech_timeout_s = no_speech_timeout_s
        if vad is not None:
            self._vad = vad
        else:
            try:
                from stt.silero_vad import SileroVADAdapter

                self._vad = SileroVADAdapter(
                    sample_rate=sample_rate,
                    energy_fallback=default_vad,
                )
            except Exception:
                self._vad = default_vad
        self.device              = device
        # Honest endpointing timestamps updated on every record() call
        self.last_endpoint_ms: Optional[float] = None
        self.last_finalized_monotonic: Optional[float] = None
        self.last_speech_ended_monotonic: Optional[float] = None

    def record(
        self,
        no_speech_timeout_s: Optional[float] = None,
        *,
        on_chunk: Optional[Callable[[np.ndarray, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[np.ndarray]:
        """
        Block until silence is detected after speech, then return the
        captured audio.

        Returns
        -------
        np.ndarray (float32, mono, 16 kHz) — the captured utterance.
        None — if no_speech_timeout_s elapsed without any detected speech.
        """
        wait_timeout_s        = self.no_speech_timeout_s if no_speech_timeout_s is None else no_speech_timeout_s
        silence_frames_needed = max(5, int(self.silence_duration_s / CHUNK_DURATION_S))
        max_frames            = int(self.max_duration_s     / CHUNK_DURATION_S)
        max_wait_frames       = max(1, int(wait_timeout_s   / CHUNK_DURATION_S))
        min_speech_frames     = max(3, int(self.min_speech_s / CHUNK_DURATION_S))

        audio_queue: queue.Queue[np.ndarray] = queue.Queue()

        def _callback(indata, frames, time_info, status):
            if status:
                logger.debug("SilenceBasedRecorder callback status: %s", status)
            if echo_suppressor.is_muted:
                return
            audio_queue.put(indata.copy())

        # Ring buffer for pre-roll (captures audio before trigger)
        pre_roll: list[np.ndarray] = []
        chunks: list[np.ndarray]   = []

        state               = "waiting_for_speech"  # → "recording" → "done"
        consecutive_silence = 0
        speech_frame_count  = 0
        total_frames        = 0
        noise_floor_db      = -54.0
        last_speech_at: Optional[float] = None
        self.last_endpoint_ms = None
        self.last_finalized_monotonic = None
        self.last_speech_ended_monotonic = None

        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=CHUNK_SAMPLES,
            device=self.device,
            callback=_callback,
        )

        with stream:
            # Drain any initial device-open transient or hotkey click
            time.sleep(0.04)
            while not audio_queue.empty():
                try:
                    audio_queue.get_nowait()
                except queue.Empty:
                    break

            logger.debug("SilenceBasedRecorder: stream open, waiting for speech")
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    logger.info("SilenceBasedRecorder: recording cancelled by stop event.")
                    return None
                try:
                    chunk = audio_queue.get(timeout=0.05 if cancel_event is not None else 1.0)
                except queue.Empty:
                    if state == "recording" and cancel_event is None:
                        logger.warning("Audio queue timeout during recording")
                    continue

                frame = chunk.flatten()
                total_frames += 1

                # Optional K2 streaming partial hook (UI/prefetch ONLY; never executes actions).
                if on_chunk is not None:
                    try:
                        on_chunk(frame, self.sample_rate)
                    except Exception as exc:
                        logger.debug("SilenceBasedRecorder on_chunk skipped: %s", exc)

                # VAD & energy analysis on this 80ms frame
                vad_r = self._vad.analyse(frame, self.sample_rate)
                chunk_rms = vad_r.rms_db

                # Continuously track ambient background noise floor
                if chunk_rms > -80.0:
                    if chunk_rms < noise_floor_db:
                        # Quieter ambient: drop quickly
                        noise_floor_db = 0.70 * noise_floor_db + 0.30 * chunk_rms
                    else:
                        # Louder sound/speech: rise very slowly to prevent speech skewing floor
                        noise_floor_db = 0.992 * noise_floor_db + 0.008 * chunk_rms
                    noise_floor_db = max(-65.0, min(-30.0, noise_floor_db))

                active_threshold = max(-50.0, min(-28.0, noise_floor_db + 4.0))
                is_speech = (chunk_rms >= active_threshold and vad_r.has_speech) or (chunk_rms >= -42.0)

                if state == "waiting_for_speech":
                    # Maintain pre-roll buffer
                    pre_roll.append(frame)
                    if len(pre_roll) > self.pre_roll_frames:
                        pre_roll.pop(0)

                    if is_speech:
                        # Transition: start recording
                        state = "recording"
                        consecutive_silence = 0
                        speech_frame_count  = 1
                        last_speech_at = time.perf_counter()
                        chunks = list(pre_roll)  # include pre-roll
                        logger.debug(
                            "SilenceBasedRecorder: speech started (rms=%.1fdB, thresh=%.1fdB, floor=%.1fdB)",
                            chunk_rms, active_threshold, noise_floor_db,
                        )

                    elif total_frames >= max_wait_frames:
                        logger.info("SilenceBasedRecorder: max waiting duration reached with no speech detected.")
                        return None

                elif state == "recording":
                    chunks.append(frame)

                    if is_speech:
                        consecutive_silence = 0
                        speech_frame_count += 1
                        last_speech_at = time.perf_counter()
                    else:
                        consecutive_silence += 1

                        # Transient rejection: if only 1-2 frames of speech were detected (< min_speech_frames)
                        # and then silence followed, it was an isolated click, breath, or key release.
                        # Do NOT stop recording; reset back to "waiting_for_speech" so Bujji patiently waits for the actual sentence!
                        if speech_frame_count < min_speech_frames and consecutive_silence >= 5:
                            logger.debug(
                                "SilenceBasedRecorder: transient click/breath discarded (speech_frames=%d < %d), resetting to wait",
                                speech_frame_count, min_speech_frames,
                            )
                            state = "waiting_for_speech"
                            consecutive_silence = 0
                            speech_frame_count  = 0
                            chunks.clear()
                            pre_roll.clear()
                            continue

                    # Stop condition: genuine speech confirmed AND followed by full silence duration
                    enough_speech  = speech_frame_count  >= min_speech_frames
                    enough_silence = consecutive_silence >= silence_frames_needed

                    if enough_speech and enough_silence:
                        logger.debug(
                            "SilenceBasedRecorder: silence detected (%.2f s after %d speech frames), stopping",
                            consecutive_silence * CHUNK_DURATION_S,
                            speech_frame_count,
                        )
                        # Trim excess trailing silence frames so Whisper does not hallucinate
                        # Keep 3 frames (240ms) of trailing padding for natural decay
                        keep_pad_frames = min(3, consecutive_silence)
                        trim_count = consecutive_silence - keep_pad_frames
                        if trim_count > 0 and len(chunks) > trim_count:
                            chunks = chunks[:-trim_count]
                        break

                    # Hard cap during recording
                    if total_frames >= max_frames:
                        logger.info(
                            "SilenceBasedRecorder: max duration %.1f s reached",
                            self.max_duration_s,
                        )
                        break

        if not chunks:
            logger.info("SilenceBasedRecorder: no speech captured.")
            return None

        audio = np.concatenate(chunks, axis=0).astype(np.float32)
        now_mono = time.perf_counter()
        self.last_finalized_monotonic = now_mono
        self.last_speech_ended_monotonic = last_speech_at
        if last_speech_at is not None:
            self.last_endpoint_ms = round(max(0.0, (now_mono - last_speech_at) * 1000.0), 3)
        duration_s = len(audio) / self.sample_rate
        logger.info(
            "SilenceBasedRecorder: captured %.2f s of audio (speech_frames=%d, endpoint_ms=%s)",
            duration_s,
            speech_frame_count,
            self.last_endpoint_ms,
        )
        return audio


# Module-level singleton
default_silence_recorder = SilenceBasedRecorder()
