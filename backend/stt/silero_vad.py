"""
stt/silero_vad.py -- Silero VAD wrapper (via faster_whisper's bundled ONNX) with EnergyVAD fallback.

Reuses faster_whisper.vad (onnxruntime, zero extra dependencies) when available and
automatically falls back to EnergyVAD in headless CI environments where ONNX/faster_whisper
is absent. Exposes semantic endpoint helper extending pause grace after EN/TE connectors.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import numpy as np

from stt.streaming import is_incomplete_utterance
from stt.vad import EnergyVAD, VADResult

logger = logging.getLogger("bujji.stt.silero_vad")


class SileroVADAdapter:
    """Drop-in VAD adapter backed by Silero ONNX (via faster_whisper.vad) or EnergyVAD fallback."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        threshold: float = 0.35,
        energy_fallback: Optional[EnergyVAD] = None,
        prefer_silero: Optional[bool] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.threshold = float(threshold)
        self._energy = energy_fallback or EnergyVAD(
            sample_rate=sample_rate,
            energy_threshold_db=-48.0,
            min_speech_frames=1,
            speech_ratio_min=0.05,
        )
        if prefer_silero is None:
            mode = os.environ.get("BUJJI_STT_VAD_ENGINE", "silero").strip().lower()
            prefer_silero = mode != "energy"

        self._silero_available = False
        self._vad_options_cls = None
        self._get_timestamps_fn = None
        if prefer_silero:
            try:
                from faster_whisper.vad import VadOptions, get_speech_timestamps

                self._vad_options_cls = VadOptions
                self._get_timestamps_fn = get_speech_timestamps
                self._silero_available = True
                logger.info("SileroVADAdapter initialized (engine=silero_onnx, threshold=%.2f).", self.threshold)
            except Exception as exc:
                logger.info("Silero ONNX unavailable (%s); using EnergyVAD fallback.", exc)

    @property
    def engine_name(self) -> str:
        return "silero_onnx" if self._silero_available else "energy"

    def analyse(self, audio: np.ndarray, sample_rate: Optional[int] = None) -> VADResult:
        """Analyse audio frame/buffer and return a standard VADResult."""
        sr = sample_rate or self.sample_rate
        mono = audio.mean(axis=1) if audio.ndim > 1 else audio
        mono_f = mono.astype(np.float32, copy=False)
        if len(mono_f) == 0:
            return VADResult(has_speech=False, speech_ratio=0.0, rms_db=-120.0, peak_db=-120.0)

        rms_db = float(20.0 * np.log10(np.sqrt(np.mean(mono_f ** 2)) + 1e-12))
        peak_db = float(20.0 * np.log10(np.abs(mono_f).max() + 1e-12))

        # Silero works best on >= 512 samples (32ms at 16kHz); use EnergyVAD for tiny buffers
        if self._silero_available and len(mono_f) >= 512:
            try:
                opts = self._vad_options_cls(
                    threshold=self.threshold,
                    min_speech_duration_ms=80,
                    min_silence_duration_ms=100,
                )
                ts = self._get_timestamps_fn(mono_f, opts, sampling_rate=sr)
                speech_samples = sum(max(0, int(seg["end"]) - int(seg["start"])) for seg in ts)
                ratio = float(speech_samples) / float(len(mono_f))
                return VADResult(
                    has_speech=bool(ts),
                    speech_ratio=ratio,
                    rms_db=rms_db,
                    peak_db=peak_db,
                    speech_start_s=(float(ts[0]["start"]) / sr) if ts else 0.0,
                    speech_end_s=(float(ts[-1]["end"]) / sr) if ts else 0.0,
                    duration_s=len(mono_f) / sr,
                )
            except Exception as exc:
                logger.debug("Silero inference failed; falling back to EnergyVAD: %s", exc)

        return self._energy.analyse(mono_f, sample_rate=sr)

    @staticmethod
    def required_silence_s(
        base_silence_s: float,
        partial_text: str = "",
        continuation_bonus_s: float = 0.6,
    ) -> float:
        """Extend silence endpoint window when partial ends on EN/TE continuation connectors."""
        if is_incomplete_utterance(partial_text):
            return max(base_silence_s, base_silence_s + continuation_bonus_s)
        return base_silence_s
