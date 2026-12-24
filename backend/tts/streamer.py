"""
tts/streamer.py -- Sentence-chunked streaming TTS playback with instant barge-in stop.

Design guarantees:
  - Synthesizes incrementally as LLM tokens arrive (English + Telugu sentence boundaries).
  - Strictly delegates synthesis to a TTSManager-compatible callable — never imports engine SDKs.
  - Stamps every queued sentence with turn_id so stale audio from interrupted turns is dropped.
  - Plays audio in small interruptible chunks (~25 ms) so stop() halts output well under 200 ms.
  - Reuses the local phrase bank for instant backchanneling/progress narration when available.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional

from voice.contracts import StreamingTTSError

logger = logging.getLogger("bujji.tts.streamer")

# Sentence boundary regex supporting ASCII punctuation and Indic danda (। / ॥)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?।॥\n])\s+")
_HARD_PUNCT_CHARS = (".", "!", "?", "।", "॥", "\n")


class SentenceChunker:
    """Incrementally splits streaming LLM text deltas into speakable sentence chunks."""

    def __init__(self, *, min_chars: int = 12, max_chars: int = 240) -> None:
        self.min_chars = max(1, int(min_chars))
        self.max_chars = max(self.min_chars, int(max_chars))
        self._buffer = ""

    def push(self, delta: str) -> List[str]:
        """Append a token delta and return any completed sentence chunks."""
        if not delta:
            return []
        self._buffer += delta
        chunks: List[str] = []

        while True:
            parts = _SENTENCE_END_RE.split(self._buffer, maxsplit=1)
            if len(parts) == 2 and len(parts[0].strip()) >= self.min_chars:
                chunks.append(parts[0].strip())
                self._buffer = parts[1]
                continue

            if len(self._buffer) >= self.max_chars:
                # Split cleanly on the last whitespace before max_chars
                cut = self._buffer.rfind(" ", 0, self.max_chars)
                if cut <= 0:
                    cut = self.max_chars
                piece = self._buffer[:cut].strip()
                if piece:
                    chunks.append(piece)
                self._buffer = self._buffer[cut:].lstrip()
                continue
            break

        return chunks

    def flush(self) -> List[str]:
        """Flush any trailing text remaining in the buffer at end-of-stream."""
        rem = self._buffer.strip()
        self._buffer = ""
        return [rem] if rem else []

    def reset(self) -> None:
        self._buffer = ""


@dataclass(frozen=True)
class _QueuedUtterance:
    turn_id: int
    task_id: str
    text: str
    language: str
    enqueued_at: float


class StreamingTTSPlayer:
    """Abortable sentence-by-sentence TTS queue with turn_id stale-audio rejection."""

    def __init__(
        self,
        *,
        synthesize_fn: Callable[[str, str], bytes],
        play_fn: Callable[[bytes, threading.Event], None],
        is_turn_active: Optional[Callable[[int], bool]] = None,
        on_first_audio: Optional[Callable[[int, float], None]] = None,
        on_speaking_change: Optional[Callable[[bool], None]] = None,
        phrase_bank=None,
        chunk_ms: int = 25,
    ) -> None:
        self._synthesize_fn = synthesize_fn
        self._play_fn = play_fn
        self._is_turn_active = is_turn_active
        self._on_first_audio = on_first_audio
        self._on_speaking_change = on_speaking_change
        self._phrase_bank = phrase_bank
        self.chunk_ms = max(10, int(chunk_ms))

        self._queue: queue.Queue[Optional[_QueuedUtterance]] = queue.Queue()
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self._active_turn_id: int = 0
        self._first_audio_reported_for: set[int] = set()
        self._worker: Optional[threading.Thread] = None
        self._is_speaking = False
        self._stopped = False

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._is_speaking

    def start(self) -> None:
        """Start the background playback worker if not already running."""
        with self._lock:
            if self._worker and self._worker.is_alive():
                return
            self._stopped = False
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="bujji-streaming-tts",
                daemon=True,
            )
            self._worker.start()

    def begin_turn(self, turn_id: int) -> None:
        """Prepare the streamer for a new turn, clearing previous cancellation flags."""
        self.start()
        with self._lock:
            self._active_turn_id = turn_id
            self._cancel_event = threading.Event()
            self._first_audio_reported_for.discard(turn_id)

    def enqueue(self, text: str, *, turn_id: int, task_id: str, language: str = "en") -> bool:
        """Enqueue a sentence for synthesis & playback if turn_id is still active."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        if not self._turn_allowed(turn_id):
            return False
        self.start()
        self._queue.put(
            _QueuedUtterance(
                turn_id=turn_id,
                task_id=task_id,
                text=cleaned,
                language=language,
                enqueued_at=time.perf_counter(),
            )
        )
        return True

    def stream_tokens(
        self,
        tokens: Iterable[str],
        *,
        turn_id: int,
        task_id: str,
        language: str = "en",
        cancel_event: Optional[threading.Event] = None,
        min_chars: int = 12,
    ) -> int:
        """Consume an LLM token iterable, chunk into sentences, and enqueue incrementally."""
        self.begin_turn(turn_id)
        chunker = SentenceChunker(min_chars=min_chars)
        enqueued = 0
        for tok in tokens:
            if (cancel_event is not None and cancel_event.is_set()) or not self._turn_allowed(turn_id):
                break
            for sentence in chunker.push(tok):
                if self.enqueue(sentence, turn_id=turn_id, task_id=task_id, language=language):
                    enqueued += 1

        if (cancel_event is None or not cancel_event.is_set()) and self._turn_allowed(turn_id):
            for tail in chunker.flush():
                if self.enqueue(tail, turn_id=turn_id, task_id=task_id, language=language):
                    enqueued += 1
        return enqueued

    def play_backchannel(
        self,
        *,
        turn_id: int,
        language: str = "en",
        is_working: bool = True,
    ) -> bool:
        """Play a pre-rendered local acknowledgement phrase if phrase bank is available."""
        if self._phrase_bank is None or not getattr(self._phrase_bank, "is_available", False):
            return False
        if not self._turn_allowed(turn_id):
            return False
        try:
            wav_bytes = self._phrase_bank.get_acknowledgement(
                language=language,
                is_working=is_working,
            )
        except Exception:
            return False
        if not wav_bytes:
            return False
        with self._lock:
            cancel_ev = self._cancel_event
        self._play_fn(wav_bytes, cancel_ev)
        return True

    def stop(self) -> float:
        """Immediately abort active audio and drain queued sentences. Returns elapsed stop ms."""
        t0 = time.perf_counter()
        with self._lock:
            self._cancel_event.set()
            # Invalidate active turn so in-flight items are rejected
            self._active_turn_id = -1

        drained = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self._queue.put(None)
                break
            drained += 1

        stop_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        logger.debug("streaming_tts_stop drained=%d stop_ms=%.3f", drained, stop_ms)
        return stop_ms

    def shutdown(self, timeout_s: float = 1.0) -> None:
        """Stop playback and cleanly terminate the background worker thread."""
        self.stop()
        with self._lock:
            self._stopped = True
            worker = self._worker
        self._queue.put(None)
        if worker and worker.is_alive():
            worker.join(timeout=timeout_s)

    def _turn_allowed(self, turn_id: int) -> bool:
        with self._lock:
            if self._stopped or self._active_turn_id != turn_id:
                return False
        if self._is_turn_active is not None:
            return bool(self._is_turn_active(turn_id))
        return True

    def _set_speaking(self, active: bool) -> None:
        cb: Optional[Callable[[bool], None]] = None
        with self._lock:
            if self._is_speaking == active:
                return
            self._is_speaking = active
            cb = self._on_speaking_change
        if cb is not None:
            try:
                cb(active)
            except Exception:
                pass

    def _worker_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                break
            if not self._turn_allowed(item.turn_id):
                continue

            with self._lock:
                cancel_ev = self._cancel_event

            if cancel_ev.is_set():
                continue

            try:
                wav_bytes = self._synthesize_fn(item.text, item.language)
            except Exception as exc:
                err = StreamingTTSError(
                    f"Synthesis failed for turn {item.turn_id}: {exc}",
                    details={"task_id": item.task_id, "language": item.language},
                )
                logger.warning("%s", err.message)
                continue

            if not wav_bytes or cancel_ev.is_set() or not self._turn_allowed(item.turn_id):
                continue

            report_first = False
            with self._lock:
                if item.turn_id not in self._first_audio_reported_for:
                    self._first_audio_reported_for.add(item.turn_id)
                    report_first = True

            if report_first and self._on_first_audio is not None:
                latency_ms = round((time.perf_counter() - item.enqueued_at) * 1000.0, 3)
                try:
                    self._on_first_audio(item.turn_id, latency_ms)
                except Exception:
                    pass

            self._set_speaking(True)
            try:
                self._play_fn(wav_bytes, cancel_ev)
            except Exception as exc:
                logger.warning(
                    "Streaming TTS playback failed task_id=%s: %s", item.task_id, exc
                )
            finally:
                if self._queue.empty():
                    self._set_speaking(False)


def play_wav_bytes_interruptible(
    wav_bytes: bytes,
    cancel_event: threading.Event,
    *,
    chunk_ms: int = 25,
) -> bool:
    """Play WAV bytes in small interruptible chunks via sounddevice; returns False if cancelled."""
    if not wav_bytes or cancel_event.is_set():
        return False

    import io

    import sounddevice as sd
    import soundfile as sf

    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
    block = max(128, int(sr * (chunk_ms / 1000.0)))
    channels = data.shape[1]

    with sd.OutputStream(samplerate=sr, channels=channels, dtype="float32") as stream:
        for start in range(0, len(data), block):
            if cancel_event.is_set():
                try:
                    stream.abort()
                except Exception:
                    pass
                return False
            stream.write(data[start : start + block])
    return not cancel_event.is_set()
