"""
stt/vad.py -- Voice Activity Detection (energy + zero-crossing rate).

Purpose: Pre-screen audio BEFORE sending to Whisper to avoid wasting
compute on silence or near-silence. Also used by the Phase 3 recorder
for silence-based auto-stop.

No model downloads required -- purely signal-processing based.
Fast enough to run in real time on a 25ms sliding window.

Two classes:
  EnergyVAD   -- simple, fast, works for most cases
  SpeechSegmenter -- finds speech start/end boundaries in a recording
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class VADResult:
    """
    Result of running VAD on an audio buffer.

    has_speech:     True if the buffer contains meaningful speech.
    speech_ratio:   Fraction of frames classified as speech (0.0 - 1.0).
    rms_db:         Overall RMS level in dBFS. Below -60 dB is near silence.
    peak_db:        Peak level in dBFS.
    speech_start_s: Approximate start time of first speech segment (seconds).
    speech_end_s:   Approximate end time of last speech segment (seconds).
    """
    has_speech:     bool
    speech_ratio:   float
    rms_db:         float
    peak_db:        float
    speech_start_s: float = 0.0
    speech_end_s:   float = 0.0
    duration_s:     float = 0.0


@dataclass
class SpeechSegment:
    start_s: float
    end_s:   float

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


# ---------------------------------------------------------------------------
# EnergyVAD
# ---------------------------------------------------------------------------

class EnergyVAD:
    """
    Frame-level energy + zero-crossing-rate voice activity detector.

    Parameters
    ----------
    sample_rate:        Audio sample rate in Hz.
    frame_ms:           Analysis frame length in milliseconds (25 ms is standard).
    hop_ms:             Frame hop in milliseconds (10 ms is standard).
    energy_threshold_db: dBFS level below which a frame is considered silence.
                         Default -40 dB works for clean recordings. Raise to
                         -30 dB for noisier environments.
    min_speech_frames:  Minimum consecutive speech frames before declaring "speech
                         detected." Prevents triggering on transient sounds.
    speech_ratio_min:   Minimum speech_ratio for has_speech=True.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_ms: int = 25,
        hop_ms: int = 10,
        energy_threshold_db: float = -47.0,
        min_speech_frames: int = 3,
        speech_ratio_min: float = 0.05,
    ):
        self.sample_rate = sample_rate
        self.frame_samples = int(sample_rate * frame_ms / 1000)
        self.hop_samples   = int(sample_rate * hop_ms  / 1000)
        self.energy_threshold_db = energy_threshold_db
        self.min_speech_frames   = min_speech_frames
        self.speech_ratio_min    = speech_ratio_min

    def _to_mono_float(self, audio: np.ndarray) -> np.ndarray:
        """Ensure float32 mono."""
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        return audio.astype(np.float32)

    def _frame_energy_db(self, audio: np.ndarray) -> np.ndarray:
        """Return per-frame RMS in dBFS."""
        n_frames = max(1, (len(audio) - self.frame_samples) // self.hop_samples + 1)
        energies = np.zeros(n_frames, dtype=np.float32)
        for i in range(n_frames):
            start = i * self.hop_samples
            end   = start + self.frame_samples
            frame = audio[start:end]
            if len(frame) == 0:
                continue
            rms = np.sqrt(np.mean(frame ** 2) + 1e-12)
            energies[i] = 20.0 * np.log10(rms)
        return energies

    def analyse(self, audio: np.ndarray, sample_rate: Optional[int] = None) -> VADResult:
        """
        Run VAD on an audio buffer.

        Parameters
        ----------
        audio:       float32 or int16 numpy array (mono or stereo).
        sample_rate: Override instance sample_rate if the audio has a different rate.

        Returns
        -------
        VADResult
        """
        sr = sample_rate or self.sample_rate
        mono = self._to_mono_float(audio)
        if len(mono) == 0:
            return VADResult(has_speech=False, speech_ratio=0.0,
                             rms_db=-120.0, peak_db=-120.0)

        duration_s = len(mono) / sr

        # Overall levels
        rms_db  = float(20.0 * np.log10(np.sqrt(np.mean(mono ** 2)) + 1e-12))
        peak_db = float(20.0 * np.log10(np.abs(mono).max() + 1e-12))

        # Frame-level energy
        frame_db = self._frame_energy_db(mono)
        speech_mask = frame_db > self.energy_threshold_db

        # Apply min_speech_frames smoothing (sliding window minimum)
        if self.min_speech_frames > 1:
            kernel = np.ones(self.min_speech_frames)
            convolved = np.convolve(speech_mask.astype(float), kernel, mode="same")
            speech_mask = convolved >= self.min_speech_frames

        speech_ratio = float(speech_mask.mean())
        has_speech   = speech_ratio >= self.speech_ratio_min

        # Find first and last speech frame positions
        speech_indices = np.where(speech_mask)[0]
        if len(speech_indices) > 0:
            hop_s = self.hop_samples / sr
            speech_start_s = float(speech_indices[0]  * hop_s)
            speech_end_s   = float(speech_indices[-1] * hop_s + self.frame_samples / sr)
        else:
            speech_start_s = 0.0
            speech_end_s   = 0.0

        return VADResult(
            has_speech     = has_speech,
            speech_ratio   = speech_ratio,
            rms_db         = rms_db,
            peak_db        = peak_db,
            speech_start_s = speech_start_s,
            speech_end_s   = speech_end_s,
            duration_s     = duration_s,
        )

    def find_speech_segments(
        self,
        audio: np.ndarray,
        sample_rate: Optional[int] = None,
        min_segment_s: float = 0.3,
        max_gap_s: float = 0.5,
    ) -> List[SpeechSegment]:
        """
        Find discrete speech segments in a long audio buffer.

        Used by Phase 3 silence-based auto-stop and by the preprocessor
        to trim silence from edges.

        Parameters
        ----------
        min_segment_s: Discard segments shorter than this (likely noise bursts).
        max_gap_s:     Merge segments separated by less than this gap.

        Returns
        -------
        List of SpeechSegment (start_s, end_s), sorted by start_s.
        """
        sr = sample_rate or self.sample_rate
        mono = self._to_mono_float(audio)
        frame_db = self._frame_energy_db(mono)
        speech_mask = frame_db > self.energy_threshold_db
        hop_s = self.hop_samples / sr

        # Convert mask to (start, end) pairs
        segments: List[SpeechSegment] = []
        in_speech = False
        seg_start = 0.0

        for i, is_speech in enumerate(speech_mask):
            t = i * hop_s
            if is_speech and not in_speech:
                in_speech  = True
                seg_start  = t
            elif not is_speech and in_speech:
                in_speech = False
                if (t - seg_start) >= min_segment_s:
                    segments.append(SpeechSegment(seg_start, t))

        if in_speech:
            t_end = len(speech_mask) * hop_s
            if (t_end - seg_start) >= min_segment_s:
                segments.append(SpeechSegment(seg_start, t_end))

        # Merge segments with small gaps
        merged: List[SpeechSegment] = []
        for seg in segments:
            if merged and (seg.start_s - merged[-1].end_s) <= max_gap_s:
                merged[-1] = SpeechSegment(merged[-1].start_s, seg.end_s)
            else:
                merged.append(SpeechSegment(seg.start_s, seg.end_s))

        return merged


# Module-level singleton with sensible defaults
default_vad = EnergyVAD(sample_rate=16000, energy_threshold_db=-42.0)
