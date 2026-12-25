"""
stt/streaming.py -- Streaming STT coordinator with partial transcripts & semantic endpointing.

Combines:
  - Fast partial hypotheses (Vosk streaming recognizer when installed, or pluggable backend)
  - High-accuracy final transcription (Faster-Whisper or injected final engine)
  - EnergyVAD / optional Silero VAD speech framing
  - Semantic pause extension so mid-sentence connectors (English + transliterated Telugu)
    do not prematurely finalize an utterance
  - Echo-suppressor-gated barge-in speech detector requiring sustained frames

Designed for 100% deterministic headless testing via clean Protocol dependency injection;
no hardware or ML imports are required at module import time.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Callable, List, Optional, Protocol, Tuple

import numpy as np

from stt.vad import EnergyVAD
from voice.contracts import StreamingSTTError, TranscriptEvent

logger = logging.getLogger("bujji.stt.streaming")

# Trailing tokens that indicate the speaker is pausing mid-thought (EN + Telugu)
_CONTINUATION_TAIL_TOKENS = frozenset({
    "and", "or", "but", "because", "so", "then", "to", "for", "with", "about",
    "if", "when", "that", "which", "who", "the", "a", "an", "my", "your",
    "open", "send", "call", "tell", "search", "play",
    # Telugu / transliterated Telugu connectors
    "mariyu", "kani", "ante", "endukante", "tarvata", "inkoka", "leda", "lo",
    "ki", "nu", "ni", "gurinchi", "chesi", "అని", "కానీ", "మరియు", "తర్వాత", "లేదా",
})

_WORD_RE = re.compile(r"[^\s.,!?;:]+")


class PartialRecognizer(Protocol):
    """Streaming recognizer returning incremental partial text from float32 audio chunks."""

    def accept_chunk(self, chunk: np.ndarray, sample_rate: int) -> Optional[str]:
        ...

    def reset(self) -> None:
        ...


class FinalTranscriber(Protocol):
    """High-accuracy final utterance transcriber."""

    def transcribe_buffer(
        self, audio: np.ndarray, sample_rate: int, language: Optional[str] = None
    ) -> Tuple[str, str, Optional[float]]:
        """Return (text, detected_language, optional_confidence_0_to_1)."""
        ...


def is_incomplete_utterance(text: str) -> bool:
    """True when text ends on a dangling connector, signaling a mid-sentence pause."""
    tokens = _WORD_RE.findall((text or "").strip().lower())
    if not tokens:
        return False
    return tokens[-1] in _CONTINUATION_TAIL_TOKENS


class BargeInDetector:
    """Sustained-speech detector gated by optional echo suppression to avoid false interrupts."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        rms_threshold_db: float = -34.0,
        min_consecutive_frames: int = 3,
        echo_suppressor=None,
    ) -> None:
        self.sample_rate = sample_rate
        self.rms_threshold_db = rms_threshold_db
        self.min_consecutive_frames = max(1, int(min_consecutive_frames))
        self._echo_suppressor = echo_suppressor
        self._speech_streak = 0

    def reset(self) -> None:
        self._speech_streak = 0

    def feed_frame(self, frame: np.ndarray) -> bool:
        """Return True once sustained user speech exceeds threshold for min_consecutive_frames."""
        if frame is None or len(frame) == 0:
            self._speech_streak = 0
            return False

        # Respect acoustic echo suppressor window when Bujji TTS just began/is playing
        if self._echo_suppressor is not None:
            is_suppressed = getattr(self._echo_suppressor, "is_suppressed", None)
            if callable(is_suppressed):
                try:
                    if is_suppressed():
                        self._speech_streak = 0
                        return False
                except Exception:
                    pass

        mono = frame.mean(axis=1) if frame.ndim > 1 else frame
        mono_f = mono.astype(np.float32, copy=False)
        rms = float(np.sqrt(np.mean(mono_f ** 2) + 1e-12))
        rms_db = 20.0 * float(np.log10(rms + 1e-12))

        if rms_db >= self.rms_threshold_db:
            self._speech_streak += 1
        else:
            self._speech_streak = 0

        if self._speech_streak >= self.min_consecutive_frames:
            self._speech_streak = 0
            return True
        return False


class SemanticEndpointDetector:
    """Tracks speech/silence boundaries with longer grace period after continuation words."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        energy_threshold_db: float = -45.0,
        base_silence_ms: int = 700,
        continuation_silence_ms: int = 1300,
        max_utterance_s: float = 20.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.base_silence_ms = max(100, int(base_silence_ms))
        self.continuation_silence_ms = max(self.base_silence_ms, int(continuation_silence_ms))
        self.max_utterance_s = max(1.0, float(max_utterance_s))
        self._vad = EnergyVAD(
            sample_rate=sample_rate,
            energy_threshold_db=energy_threshold_db,
            min_speech_frames=1,
            speech_ratio_min=0.1,
        )
        self.reset()

    def reset(self) -> None:
        self._speech_seen = False
        self._silence_ms = 0.0
        self._total_ms = 0.0

    @property
    def speech_seen(self) -> bool:
        return self._speech_seen

    def process_chunk(self, chunk: np.ndarray, partial_text: str = "") -> bool:
        """Feed one audio chunk. Returns True when utterance endpoint is reached."""
        if chunk is None or len(chunk) == 0:
            return False
        chunk_ms = (len(chunk) / float(self.sample_rate)) * 1000.0
        self._total_ms += chunk_ms

        vad_res = self._vad.analyse(chunk, sample_rate=self.sample_rate)
        if vad_res.has_speech:
            self._speech_seen = True
            self._silence_ms = 0.0
            return self._total_ms >= self.max_utterance_s * 1000.0

        if not self._speech_seen:
            return False

        self._silence_ms += chunk_ms
        needed_ms = (
            self.continuation_silence_ms
            if is_incomplete_utterance(partial_text)
            else self.base_silence_ms
        )
        if self._silence_ms >= needed_ms:
            return True
        return self._total_ms >= self.max_utterance_s * 1000.0


class StreamingSTTSession:
    """Single-turn streaming STT coordinator emitting partials and a final TranscriptEvent."""

    def __init__(
        self,
        *,
        turn_id: int,
        task_id: str,
        sample_rate: int = 16000,
        language: str = "en",
        partial_recognizer: Optional[PartialRecognizer] = None,
        final_transcriber: Optional[FinalTranscriber] = None,
        endpoint_detector: Optional[SemanticEndpointDetector] = None,
        on_partial: Optional[Callable[[TranscriptEvent], None]] = None,
        partial_engine_name: str = "vosk",
        final_engine_name: str = "faster_whisper",
    ) -> None:
        self.turn_id = turn_id
        self.task_id = task_id
        self.sample_rate = sample_rate
        self.language = language
        self._partial_rec = partial_recognizer
        self._final_tr = final_transcriber
        self._endpoint = endpoint_detector or SemanticEndpointDetector(sample_rate=sample_rate)
        self._on_partial = on_partial
        self._partial_engine_name = partial_engine_name
        self._final_engine_name = final_engine_name

        self._chunks: List[np.ndarray] = []
        self._last_partial = ""
        self._started_at = time.perf_counter()
        self.first_partial_ms: Optional[float] = None
        self.endpoint_ms: Optional[float] = None
        self.stt_final_ms: Optional[float] = None

    def push_chunk(
        self,
        chunk: np.ndarray,
        cancel_event=None,
    ) -> Optional[TranscriptEvent]:
        """Process one incoming audio chunk. Returns a partial TranscriptEvent if updated."""
        if cancel_event is not None and cancel_event.is_set():
            return None
        if chunk is None or len(chunk) == 0:
            return None

        mono = chunk.mean(axis=1) if chunk.ndim > 1 else chunk
        mono_f = mono.astype(np.float32, copy=False)
        self._chunks.append(mono_f)

        event: Optional[TranscriptEvent] = None
        if self._partial_rec is not None:
            try:
                text = self._partial_rec.accept_chunk(mono_f, self.sample_rate)
            except Exception as exc:
                logger.warning("Partial STT failed task_id=%s: %s", self.task_id, exc)
                text = None

            if text and text.strip() and text.strip() != self._last_partial:
                self._last_partial = text.strip()
                elapsed_ms = round((time.perf_counter() - self._started_at) * 1000.0, 3)
                if self.first_partial_ms is None:
                    self.first_partial_ms = elapsed_ms
                event = TranscriptEvent(
                    turn_id=self.turn_id,
                    task_id=self.task_id,
                    text=self._last_partial,
                    is_final=False,
                    language=self.language,
                    engine=self._partial_engine_name,
                    latency_ms=elapsed_ms,
                )
                if self._on_partial is not None:
                    self._on_partial(event)

        if self._endpoint.process_chunk(mono_f, partial_text=self._last_partial):
            if self.endpoint_ms is None:
                self.endpoint_ms = round((time.perf_counter() - self._started_at) * 1000.0, 3)
        return event

    @property
    def endpoint_reached(self) -> bool:
        return self.endpoint_ms is not None

    def finalize(self, cancel_event=None) -> Optional[TranscriptEvent]:
        """Run high-accuracy final transcription on buffered audio and return final event."""
        if cancel_event is not None and cancel_event.is_set():
            return None
        if not self._chunks:
            return None

        audio = np.concatenate(self._chunks, axis=0)
        t0 = time.perf_counter()

        if self._final_tr is not None:
            try:
                text, lang, conf = self._final_tr.transcribe_buffer(
                    audio, self.sample_rate, language=self.language
                )
            except Exception as exc:
                raise StreamingSTTError(
                    f"Final transcription failed: {exc}",
                    details={"task_id": self.task_id, "engine": self._final_engine_name},
                ) from exc
            engine_name = self._final_engine_name
        else:
            text, lang, conf = self._last_partial, self.language, None
            engine_name = self._partial_engine_name

        self.stt_final_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        cleaned = (text or "").strip()
        if not cleaned:
            return None

        return TranscriptEvent(
            turn_id=self.turn_id,
            task_id=self.task_id,
            text=cleaned,
            is_final=True,
            language=lang or self.language,
            confidence=conf,
            engine=engine_name,
            latency_ms=self.stt_final_ms,
        )

    def reset(self) -> None:
        self._chunks.clear()
        self._last_partial = ""
        self._endpoint.reset()
        if self._partial_rec is not None:
            try:
                self._partial_rec.reset()
            except Exception:
                pass


class VoskPartialAdapter:
    """Optional streaming partial adapter backed by Vosk when installed and model exists."""

    def __init__(self, model_path: str, sample_rate: int = 16000) -> None:
        try:
            import json as _json

            from vosk import KaldiRecognizer, Model
        except ImportError as exc:
            raise StreamingSTTError(
                "Vosk is not installed; streaming partials unavailable.",
                details={"dependency": "vosk"},
            ) from exc

        self._json = _json
        self._model = Model(model_path)
        self._rec = KaldiRecognizer(self._model, sample_rate)

    def accept_chunk(self, chunk: np.ndarray, sample_rate: int) -> Optional[str]:
        pcm16 = (np.clip(chunk, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        if self._rec.AcceptWaveform(pcm16):
            data = self._json.loads(self._rec.Result())
            return str(data.get("text", "")).strip() or None
        partial = self._json.loads(self._rec.PartialResult())
        return str(partial.get("partial", "")).strip() or None

    def reset(self) -> None:
        self._rec.Reset()


class LiveBargeInMonitor:
    """Keeps the microphone live during BOTH TTS synthesis and playback for instant barge-in.

    Feeds incoming audio frames into BargeInDetector and fires `on_barge_in(detected_at_mono)`
    at most once per monitoring window. Accepts an injectable `stream_factory` for deterministic
    headless testing; gracefully becomes a no-op if no audio input device is available.
    """

    def __init__(
        self,
        *,
        on_barge_in: Callable[[float], None],
        sample_rate: int = 16000,
        chunk_ms: int = 40,
        rms_threshold_db: float = -30.0,
        min_consecutive_frames: int = 3,
        echo_suppressor=None,
        stream_factory: Optional[Callable] = None,
        frame_processor: Optional[Callable[[np.ndarray], np.ndarray]] = None,
        on_frame: Optional[Callable[[np.ndarray], bool]] = None,
    ) -> None:
        self._on_barge_in = on_barge_in
        self.sample_rate = sample_rate
        self.chunk_samples = max(160, int(sample_rate * (chunk_ms / 1000.0)))
        self._detector = BargeInDetector(
            sample_rate=sample_rate,
            rms_threshold_db=rms_threshold_db,
            min_consecutive_frames=min_consecutive_frames,
            echo_suppressor=echo_suppressor,
        )
        self._stream_factory = stream_factory
        self._frame_processor = frame_processor
        self._on_frame = on_frame
        self._stream = None
        self._triggered = False
        self._active = False
        self.detected_monotonic: Optional[float] = None

    @property
    def triggered(self) -> bool:
        return self._triggered

    def feed_audio(self, frame: np.ndarray) -> bool:
        """Process a single mic frame; fires `on_barge_in` once when sustained speech occurs."""
        if not self._active or self._triggered:
            return False
        proc_frame = frame
        if self._frame_processor is not None:
            try:
                proc_frame = self._frame_processor(frame)
            except Exception as exc:
                logger.debug("LiveBargeInMonitor frame_processor error: %s", exc)
        if self._on_frame is not None:
            try:
                accepted = bool(self._on_frame(proc_frame))
            except Exception as exc:
                logger.debug("LiveBargeInMonitor on_frame error: %s", exc)
                accepted = False
            if accepted:
                self._triggered = True
                ts = time.perf_counter()
                self.detected_monotonic = ts
                try:
                    self._on_barge_in(ts)
                except Exception as exc:
                    logger.warning("LiveBargeInMonitor callback failed: %s", exc)
                return True
            return False
        if self._detector.feed_frame(proc_frame):
            self._triggered = True
            ts = time.perf_counter()
            self.detected_monotonic = ts
            try:
                self._on_barge_in(ts)
            except Exception as exc:
                logger.warning("LiveBargeInMonitor callback failed: %s", exc)
            return True
        return False

    def start(self) -> bool:
        """Open the live mic input stream for barge-in detection. Returns True if active."""
        if self._active:
            return True
        self._triggered = False
        self.detected_monotonic = None
        self._detector.reset()
        self._active = True

        def _callback(indata, _frames, _time_info, _status) -> None:
            self.feed_audio(indata.copy())

        try:
            if self._stream_factory is not None:
                self._stream = self._stream_factory(_callback)
            else:
                import sounddevice as sd

                self._stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self.chunk_samples,
                    callback=_callback,
                )
            if hasattr(self._stream, "start"):
                self._stream.start()
            return True
        except Exception as exc:
            logger.debug("LiveBargeInMonitor unavailable (continuing without live mic): %s", exc)
            self._stream = None
            return False

    def stop(self) -> None:
        """Close the live mic input stream cleanly."""
        self._active = False
        stream = self._stream
        self._stream = None
        if stream is None:
            return
        for method in ("stop", "close"):
            fn = getattr(stream, method, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass

    def __enter__(self) -> "LiveBargeInMonitor":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.stop()
