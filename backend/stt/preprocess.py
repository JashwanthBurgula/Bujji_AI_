"""
stt/preprocess.py -- Deterministic audio preprocessing pipeline for STT.

Steps applied before transcription:
  1. Convert input to float32 mono at 16 kHz.
  2. High-pass filter at 80 Hz (4th-order Butterworth via SOS) to remove DC offset,
     low-frequency rumble, and mic handling noises.
  3. Peak normalization and RMS-based gain boost with a safe cap (default +30 dB),
     guarding against near-zero silence to prevent amplifying noise.
  4. Optional noise reduction (noisereduce package), OFF by default.
  5. Debug mode: logs RMS and peak values per utterance and writes raw and
     preprocessed WAV files to `debug_audio/` for audio comparison.
"""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
import scipy.signal
import soundfile as sf

from stt.config import STTConfig, get_stt_config

logger = logging.getLogger("bujji.stt.preprocess")

_SOS_FILTER_CACHE: Dict[Tuple[int, float, int], np.ndarray] = {}


def _get_sos_filter(cutoff_hz: float, sr: int, order: int = 4) -> np.ndarray:
    """Cache and return 4th-order Butterworth high-pass SOS coefficients."""
    key = (order, cutoff_hz, sr)
    if key not in _SOS_FILTER_CACHE:
        # Nyquist frequency is sr / 2
        nyq = sr / 2.0
        normalized_cutoff = min(cutoff_hz / nyq, 0.99)
        _SOS_FILTER_CACHE[key] = scipy.signal.butter(
            order, normalized_cutoff, btype="highpass", output="sos"
        )
    return _SOS_FILTER_CACHE[key]


def butter_highpass_filter(
    audio: np.ndarray,
    cutoff_hz: float = 80.0,
    sr: int = 16000,
    order: int = 4,
) -> np.ndarray:
    """Apply a 4th-order Butterworth high-pass filter using second-order sections (SOS)."""
    if len(audio) == 0:
        return audio
    sos = _get_sos_filter(cutoff_hz, sr, order)
    return scipy.signal.sosfilt(sos, audio).astype(np.float32)


def to_mono_float32(audio: np.ndarray) -> np.ndarray:
    """Ensure audio is float32 mono with values normalized in [-1.0, 1.0]."""
    if audio.dtype == np.int16:
        audio = audio.astype(np.float32) / 32768.0
    elif audio.dtype == np.int32:
        audio = audio.astype(np.float32) / 2147483648.0
    elif audio.dtype != np.float32:
        audio = audio.astype(np.float32)

    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    return np.ascontiguousarray(audio, dtype=np.float32)


def resample_audio(audio: np.ndarray, src_sr: int, dst_sr: int = 16000) -> np.ndarray:
    """Resample audio to target sample rate using polyphase filtering."""
    if src_sr == dst_sr or len(audio) == 0:
        return audio
    g = math.gcd(src_sr, dst_sr)
    up = dst_sr // g
    down = src_sr // g
    return scipy.signal.resample_poly(audio, up, down).astype(np.float32)


def calculate_rms_and_peak(audio: np.ndarray) -> Tuple[float, float, float]:
    """Calculate linear RMS, RMS in dBFS, and absolute peak."""
    if len(audio) == 0:
        return 0.0, -100.0, 0.0
    peak = float(np.max(np.abs(audio)))
    rms = float(np.sqrt(np.mean(audio ** 2)))
    rms_db = 20.0 * np.log10(rms) if rms > 1e-12 else -100.0
    return rms, rms_db, peak


def normalize_audio(
    audio: np.ndarray,
    target_peak: float = 0.90,
    target_rms_db: float = -20.0,
    max_gain_db: float = 30.0,
    min_energy: float = 1e-6,
) -> Tuple[np.ndarray, float]:
    """
    Apply RMS-based gain boost with safe maximum cap, then limit to target_peak.
    Guards against dividing by near-zero on silence.
    Returns (normalized_audio, gain_applied_db).
    """
    rms, rms_db, peak = calculate_rms_and_peak(audio)

    # Pure silence guard: do not amplify background hiss or silent recordings
    if peak < min_energy or rms < min_energy:
        return audio, 0.0

    target_rms = 10.0 ** (target_rms_db / 20.0)  # e.g., -20 dBFS -> 0.10
    max_gain = 10.0 ** (max_gain_db / 20.0)      # e.g., +30 dB -> 31.62x

    gain = min(target_rms / max(rms, min_energy), max_gain)

    # Prevent clipping above target_peak
    if (peak * gain) > target_peak:
        gain = target_peak / max(peak, min_energy)

    normalized = (audio * gain).astype(np.float32)
    gain_db = 20.0 * np.log10(max(gain, 1e-12))
    return normalized, gain_db


def apply_noise_reduction(
    audio: np.ndarray,
    sr: int = 16000,
    stationary: bool = True,
) -> np.ndarray:
    """Optional noise reduction using noisereduce package."""
    try:
        import noisereduce as nr
        reduced = nr.reduce_noise(y=audio, sr=sr, stationary=stationary)
        return reduced.astype(np.float32)
    except Exception as e:
        logger.warning("Noise reduction failed: %s. Using original audio.", e)
        return audio


def preprocess_audio(
    audio: np.ndarray,
    sample_rate: int = 16000,
    config: Optional[STTConfig] = None,
    utterance_tag: Optional[str] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Complete audio preprocessing pipeline before Whisper STT.

    Parameters
    ----------
    audio:          Raw audio array (int16/float32, mono or multi-channel).
    sample_rate:    Source sample rate in Hz.
    config:         Optional STTConfig instance (defaults to get_stt_config()).
    utterance_tag:  Optional label for debug filenames (e.g. 'turn_1').

    Returns
    -------
    (processed_audio, stats_dict)
      processed_audio: 16 kHz, float32, mono, high-pass filtered, normalized.
      stats_dict:      contains 'rms_before_db', 'rms_after_db', 'peak_before',
                       'peak_after', 'gain_applied_db', 'debug_files'.
    """
    cfg = config or get_stt_config()

    # 1. Format normalization
    mono_audio = to_mono_float32(audio)
    resampled = resample_audio(mono_audio, src_sr=sample_rate, dst_sr=cfg.sample_rate)

    rms_before, rms_before_db, peak_before = calculate_rms_and_peak(resampled)

    # 2. 80 Hz 4th-order high-pass filter
    filtered = butter_highpass_filter(
        resampled,
        cutoff_hz=cfg.highpass_cutoff_hz,
        sr=cfg.sample_rate,
        order=cfg.highpass_order,
    )

    # 3. Normalization (RMS gain with safe cap & peak limiting)
    normalized, gain_applied_db = normalize_audio(
        filtered,
        target_peak=cfg.target_peak,
        target_rms_db=cfg.target_rms_db,
        max_gain_db=cfg.max_gain_db,
        min_energy=cfg.min_energy_threshold,
    )

    # 4. Optional noise reduction (disabled by default)
    if cfg.denoise:
        processed = apply_noise_reduction(
            normalized,
            sr=cfg.sample_rate,
            stationary=cfg.denoise_stationary,
        )
    else:
        processed = normalized

    rms_after, rms_after_db, peak_after = calculate_rms_and_peak(processed)

    stats: Dict[str, Any] = {
        "sample_rate": cfg.sample_rate,
        "duration_s": len(processed) / cfg.sample_rate if cfg.sample_rate > 0 else 0.0,
        "rms_before_db": rms_before_db,
        "rms_after_db": rms_after_db,
        "peak_before": peak_before,
        "peak_after": peak_after,
        "gain_applied_db": gain_applied_db,
        "debug_files": {},
    }

    logger.debug(
        "[STT Preprocess] RMS: %.1fdB -> %.1fdB | Peak: %.3f -> %.3f | Gain: %+.1fdB",
        rms_before_db,
        rms_after_db,
        peak_before,
        peak_after,
        gain_applied_db,
    )

    # 5. Debug Mode: dump before/after audio to debug_audio/
    if cfg.debug_audio:
        try:
            debug_dir = Path(cfg.debug_audio_dir)
            debug_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            tag = f"_{utterance_tag}" if utterance_tag else ""
            raw_path = debug_dir / f"{ts}{tag}_raw.wav"
            prep_path = debug_dir / f"{ts}{tag}_preprocessed.wav"

            sf.write(str(raw_path), resampled, cfg.sample_rate, subtype="PCM_16")
            sf.write(str(prep_path), processed, cfg.sample_rate, subtype="PCM_16")

            stats["debug_files"] = {
                "raw_wav": str(raw_path),
                "preprocessed_wav": str(prep_path),
            }
            logger.info("[STT Preprocess Debug] Saved audio debug: %s & %s", raw_path, prep_path)
        except Exception as e:
            logger.warning("Failed saving debug audio: %s", e)

    return processed, stats


class AudioPreprocessor:
    """Wrapper class providing object-oriented access to audio preprocessing."""

    def __init__(self, config: Optional[STTConfig] = None):
        self.config = config or get_stt_config()

    def process(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        utterance_tag: Optional[str] = None,
    ) -> Tuple[np.ndarray, int]:
        """
        Process raw audio and return (processed_audio, 16000).
        Compatible with previous AudioPreprocessor.process() signature.
        """
        processed, _ = preprocess_audio(
            audio,
            sample_rate=sample_rate,
            config=self.config,
            utterance_tag=utterance_tag,
        )
        return processed, self.config.sample_rate
