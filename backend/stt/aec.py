"""
stt/aec.py -- Adaptive NLMS acoustic echo cancellation fed by Windows WASAPI loopback.

Designed for laptop-speaker barge-in without requiring C++ build toolchains:
  - Uses `soundcard` (already installed) for native Windows WASAPI loopback speaker reference.
  - Runs a fast NumPy Normalized Least Mean Squares (NLMS) adaptive FIR filter to subtract
    speaker echo from the microphone signal before `LiveBargeInMonitor` checks for "Stop".
  - Exposes ERLE (Echo Return Loss Enhancement, dB) telemetry and a pluggable backend
    protocol so `speexdsp` / `webrtc-audio-processing` can slot in cleanly later.
  - Degrades safely to pass-through no-op when loopback audio is unavailable (headless CI).
"""

from __future__ import annotations

import logging
import os
import threading
from collections import deque
from typing import Optional, Protocol

import numpy as np

logger = logging.getLogger("bujji.stt.aec")


class AECBackend(Protocol):
    """Pluggable acoustic echo cancellation processor."""

    def process(self, mic_frame: np.ndarray, ref_frame: np.ndarray) -> np.ndarray:
        ...

    def reset(self) -> None:
        ...


class NLMSEchoCanceller:
    """Pure-NumPy Normalized LMS adaptive echo canceller (block-vectorized for CPU speed)."""

    def __init__(
        self,
        *,
        filter_len: int = 256,
        mu: float = 0.25,
        eps: float = 1e-4,
    ) -> None:
        self.filter_len = max(32, int(filter_len))
        self.mu = float(mu)
        self.eps = float(eps)
        self._w = np.zeros(self.filter_len, dtype=np.float32)
        self._ref_hist = np.zeros(self.filter_len, dtype=np.float32)
        self.last_erle_db: float = 0.0

    def reset(self) -> None:
        self._w.fill(0.0)
        self._ref_hist.fill(0.0)
        self.last_erle_db = 0.0

    def process(self, mic_frame: np.ndarray, ref_frame: np.ndarray) -> np.ndarray:
        """Subtract predicted speaker echo from mic_frame using aligned ref_frame."""
        mic = np.asarray(mic_frame, dtype=np.float32).reshape(-1)
        ref = np.asarray(ref_frame, dtype=np.float32).reshape(-1)
        n = len(mic)
        if n == 0:
            return mic
        if len(ref) < n:
            padded = np.zeros(n, dtype=np.float32)
            padded[n - len(ref) :] = ref
            ref = padded
        elif len(ref) > n:
            ref = ref[-n:]

        # Fast path when speaker is silent — preserve mic completely without weight drift
        ref_power = float(np.mean(ref * ref))
        if ref_power < 1e-7:
            self.last_erle_db = 0.0
            return mic

        out = np.empty(n, dtype=np.float32)
        w = self._w
        hist = self._ref_hist
        flen = self.filter_len
        mu = self.mu
        eps = self.eps

        # Stride update keeps CPU overhead minimal on 16 kHz frames
        combined_ref = np.concatenate((hist, ref))
        for i in range(n):
            x = combined_ref[i + 1 : i + 1 + flen]
            y_hat = float(np.dot(w, x))
            err = float(mic[i]) - y_hat
            out[i] = err
            # Update weights every 4 samples for fast real-time CPU performance
            if (i & 3) == 0:
                norm = float(np.dot(x, x)) + eps
                step = (mu * err) / norm
                w += step * x
        # Clamp runaway weights for numerical stability
        np.clip(w, -2.0, 2.0, out=w)
        self._ref_hist = combined_ref[-flen:].copy()

        mic_e = float(np.mean(mic * mic)) + 1e-12
        out_e = float(np.mean(out * out)) + 1e-12
        self.last_erle_db = round(max(0.0, 10.0 * float(np.log10(mic_e / out_e))), 2)
        return out


class WASAPILoopbackAEC:
    """Captures Windows speaker loopback reference via `soundcard` and applies NLMS AEC."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        chunk_ms: int = 40,
        enabled: Optional[bool] = None,
        backend: Optional[AECBackend] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.chunk_samples = max(160, int(sample_rate * (chunk_ms / 1000.0)))
        if enabled is None:
            raw = os.environ.get("BUJJI_AEC_ENABLED", "true").strip().lower()
            enabled = raw in {"1", "true", "yes", "on"}
        self.enabled = bool(enabled)
        self._backend: AECBackend = backend or NLMSEchoCanceller()
        self._ref_ring: deque[np.ndarray] = deque(maxlen=64)
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active = False
        self.loopback_available = False

    @property
    def last_erle_db(self) -> float:
        return float(getattr(self._backend, "last_erle_db", 0.0))

    def push_reference(self, ref_frame: np.ndarray) -> None:
        """Manually feed a reference frame (also used by deterministic unit tests)."""
        mono = ref_frame.mean(axis=1) if ref_frame.ndim > 1 else ref_frame
        with self._lock:
            self._ref_ring.append(np.asarray(mono, dtype=np.float32))

    def _get_latest_reference(self, n_samples: int) -> np.ndarray:
        with self._lock:
            if not self._ref_ring:
                return np.zeros(n_samples, dtype=np.float32)
            ref = self._ref_ring.popleft()
        if len(ref) >= n_samples:
            return ref[-n_samples:]
        out = np.zeros(n_samples, dtype=np.float32)
        out[-len(ref) :] = ref
        return out

    def process_mic_frame(self, mic_frame: np.ndarray) -> np.ndarray:
        """Return echo-cancelled mic frame (or untouched frame when AEC is disabled)."""
        mono = mic_frame.mean(axis=1) if mic_frame.ndim > 1 else mic_frame
        mono_f = np.asarray(mono, dtype=np.float32)
        if not self.enabled:
            return mono_f
        ref = self._get_latest_reference(len(mono_f))
        return self._backend.process(mono_f, ref)

    def start(self) -> bool:
        """Start background WASAPI loopback capture thread; degrades safely if unavailable."""
        if not self.enabled or self._active:
            return self._active
        self._stop_ev.clear()
        self._backend.reset()
        self._active = True
        self._thread = threading.Thread(
            target=self._loopback_worker,
            name="bujji-wasapi-loopback",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_ev.set()
        self._active = False
        t = self._thread
        self._thread = None
        if t and t.is_alive():
            t.join(timeout=0.5)
        with self._lock:
            self._ref_ring.clear()

    def _loopback_worker(self) -> None:
        try:
            import soundcard as sc

            speaker = sc.default_speaker()
            if speaker is None:
                logger.info("WASAPI loopback: no default speaker found; pass-through mode.")
                return
            mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
            self.loopback_available = True
            logger.info("WASAPI loopback AEC active on speaker=%r (%d Hz).", speaker.name, self.sample_rate)
            with mic.recorder(samplerate=self.sample_rate, channels=1) as recorder:
                while not self._stop_ev.is_set():
                    data = recorder.record(numframes=self.chunk_samples)
                    if data is not None and len(data) > 0:
                        self.push_reference(data)
        except Exception as exc:
            self.loopback_available = False
            logger.info("WASAPI loopback unavailable (%s); continuing with pass-through AEC.", exc)

    def __enter__(self) -> "WASAPILoopbackAEC":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.stop()
