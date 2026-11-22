"""
stt/preprocessor.py -- Audio preprocessing pipeline before STT.

Problem it solves: Whisper's accuracy degrades on:
  - Clipped or very quiet audio (poor SNR)
  - Wrong sample rate (Whisper internally resamples, but quality is better
    if we resample cleanly before handing it over)
  - Audio with background noise (fan, AC, keyboard)
  - Stereo audio (Whisper averages channels; we do it explicitly for control)
  - Long silence at the edges (wastes compute and can cause hallucinations)

This module applies a deterministic, fast preprocessing pipeline with
no ML model downloads. Noise reduction (noisereduce) is optional and
falls back gracefully if the library is not installed.

Usage:
    from stt.preprocessor import AudioPreprocessor
    proc = AudioPreprocessor()
    clean_audio = proc.process(raw_audio, sample_rate=44100)
    # clean_audio is float32, mono, 16000 Hz, normalised
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Target Whisper sample rate
WHISPER_SR = 16000


@dataclass
class PreprocessorConfig:
    """Tunable parameters for the preprocessing pipeline."""

    # Resampling
    target_sr: int   = WHISPER_SR  # Always resample to 16 kHz for Whisper

    # Normalisation
    target_rms_db: float = -20.0   # Target RMS level in dBFS
    max_peak: float      = 0.95    # Never exceed this peak amplitude

    # Silence trimming (uses energy threshold from VAD)
    trim_silence: bool        = True
    trim_threshold_db: float  = -45.0   # Trim frames below this level
    trim_padding_s: float     = 0.10    # Keep 100ms of silence at edges

    # Noise reduction (optional — requires noisereduce package)
    denoise: bool             = False   # Off by default; enable after testing
    denoise_stationary: bool  = True    # Stationary noise (fan, AC) vs variable

    # Minimum / maximum duration guards
    min_duration_s: float = 0.3    # Reject audio shorter than this
    max_duration_s: float = 30.0   # Truncate audio longer than this


class AudioPreprocessor:
    """
    Apply a deterministic preprocessing pipeline to raw microphone audio.

    Steps (in order):
      1. To mono
      2. Resample to 16 kHz
      3. Normalise amplitude
      4. Trim silence from edges
      5. Denoise (optional)
      6. Final peak limiter
    """

    def __init__(self, config: Optional[PreprocessorConfig] = None):
        self.cfg = config or PreprocessorConfig()
        self._has_scipy   = self._check_scipy()
        self._has_denoise = self._check_noisereduce()

    @staticmethod
    def _check_scipy() -> bool:
        try:
            import scipy.signal  # noqa: F401
            return True
        except ImportError:
            logger.warning("scipy not installed -- resampling uses linear interpolation fallback.")
            return False

    @staticmethod
    def _check_noisereduce() -> bool:
        try:
            import noisereduce  # noqa: F401
            return True
        except ImportError:
            return False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process(
        self,
        audio: np.ndarray,
        sample_rate: int,
    ) -> Tuple[np.ndarray, int]:
        """
        Run the full preprocessing pipeline.

        Parameters
        ----------
        audio:       Raw audio (float32 or int16, any channel count, any sample rate).
        sample_rate: Source sample rate in Hz.

        Returns
        -------
        (processed_audio, target_sr)
            processed_audio: float32, mono, 16 kHz, normalised.
            target_sr:       Always WHISPER_SR (16000).

        Raises
        ------
        ValueError: If audio is shorter than min_duration_s after trimming.
        """
        audio = self._ensure_float32(audio)
        audio = self._to_mono(audio)
        audio = self._resample(audio, sample_rate, self.cfg.target_sr)
        audio = self._normalise(audio)

        if self.cfg.trim_silence:
            audio = self._trim_silence(audio, self.cfg.target_sr)

        if self.cfg.denoise and self._has_denoise:
            audio = self._denoise(audio, self.cfg.target_sr)

        audio = self._peak_limit(audio)

        duration_s = len(audio) / self.cfg.target_sr

        if duration_s < self.cfg.min_duration_s:
            raise ValueError(
                f"Audio too short after preprocessing: {duration_s:.2f}s "
                f"(minimum {self.cfg.min_duration_s}s). Likely no speech detected."
            )

        if duration_s > self.cfg.max_duration_s:
            logger.warning(
                "Audio truncated from %.1fs to %.1fs.", duration_s, self.cfg.max_duration_s
            )
            audio = audio[: int(self.cfg.max_duration_s * self.cfg.target_sr)]

        logger.debug(
            "Preprocessing done: %.2fs, RMS=%.1f dBFS, peak=%.3f",
            len(audio) / self.cfg.target_sr,
            self._rms_db(audio),
            float(np.abs(audio).max()),
        )
        return audio, self.cfg.target_sr

    # ------------------------------------------------------------------
    # Pipeline steps
    # ------------------------------------------------------------------

    @staticmethod
    def _ensure_float32(audio: np.ndarray) -> np.ndarray:
        if audio.dtype == np.int16:
            return audio.astype(np.float32) / 32768.0
        if audio.dtype == np.int32:
            return audio.astype(np.float32) / 2147483648.0
        return audio.astype(np.float32)

    @staticmethod
    def _to_mono(audio: np.ndarray) -> np.ndarray:
        if audio.ndim == 1:
            return audio
        return audio.mean(axis=1)

    def _resample(self, audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
        if src_sr == dst_sr:
            return audio
        if self._has_scipy:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(src_sr, dst_sr)
            return resample_poly(audio, dst_sr // g, src_sr // g).astype(np.float32)
        else:
            # Linear interpolation fallback (lower quality but no dependency)
            new_len = int(len(audio) * dst_sr / src_sr)
            old_t = np.linspace(0, 1, len(audio))
            new_t = np.linspace(0, 1, new_len)
            return np.interp(new_t, old_t, audio).astype(np.float32)

    def _normalise(self, audio: np.ndarray) -> np.ndarray:
        """Normalise RMS to target_rms_db."""
        rms = np.sqrt(np.mean(audio ** 2) + 1e-12)
        if rms < 1e-8:
            return audio  # Near silence, don't amplify noise
        target_rms = 10 ** (self.cfg.target_rms_db / 20.0)
        gain = target_rms / rms
        return (audio * gain).astype(np.float32)

    def _trim_silence(self, audio: np.ndarray, sr: int) -> np.ndarray:
        """Remove silence from start and end, keeping a short pad."""
        frame_len = int(sr * 0.025)  # 25ms frames
        hop_len   = int(sr * 0.010)  # 10ms hop
        pad_samp  = int(self.cfg.trim_padding_s * sr)

        # Compute frame energies
        n_frames = max(1, (len(audio) - frame_len) // hop_len + 1)
        energies = np.array([
            20.0 * np.log10(np.sqrt(np.mean(audio[i*hop_len : i*hop_len + frame_len] ** 2)) + 1e-12)
            for i in range(n_frames)
        ])
        speech_mask = energies > self.cfg.trim_threshold_db
        indices = np.where(speech_mask)[0]

        if len(indices) == 0:
            return audio  # No speech found, return as-is

        first = max(0, indices[0]  * hop_len - pad_samp)
        last  = min(len(audio), indices[-1] * hop_len + frame_len + pad_samp)
        return audio[first:last]

    def _denoise(self, audio: np.ndarray, sr: int) -> np.ndarray:
        """Noise reduction using noisereduce (stationary or non-stationary)."""
        try:
            import noisereduce as nr
            return nr.reduce_noise(
                y=audio,
                sr=sr,
                stationary=self.cfg.denoise_stationary,
                prop_decrease=0.75,  # 75% noise reduction, not 100% (avoids artefacts)
            ).astype(np.float32)
        except Exception as e:
            logger.warning("Noise reduction failed: %s (skipping)", e)
            return audio

    def _peak_limit(self, audio: np.ndarray) -> np.ndarray:
        """Ensure peak amplitude never exceeds max_peak."""
        peak = np.abs(audio).max()
        if peak > self.cfg.max_peak:
            audio = audio * (self.cfg.max_peak / peak)
        return audio

    @staticmethod
    def _rms_db(audio: np.ndarray) -> float:
        return float(20.0 * np.log10(np.sqrt(np.mean(audio ** 2)) + 1e-12))


# Module-level singleton with defaults
default_preprocessor = AudioPreprocessor()
