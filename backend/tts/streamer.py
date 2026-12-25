"""
tts/streamer.py -- Sentence-chunked streaming TTS with concurrent synth-ahead & instant barge-in.

Design guarantees:
  - Synthesizes sentence 1 immediately and plays it WHILE sentence 2+ synthesize concurrently.
  - Strictly delegates synthesis to a TTSManager-compatible callable — never imports engine SDKs.
  - Stamps every queued sentence with turn_id so stale audio from interrupted turns is dropped.
  - Plays audio in small interruptible chunks (~25 ms) so stop() halts BOTH synthesis and playback
    well under 300 ms.
  - Records real `first_audio_ms` measured strictly from `endpoint_monotonic` to the first audible
    audio chunk written to the output device.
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


def split_into_sentences(text: str, *, min_chars: int = 12, max_chars: int = 240) -> List[str]:
    """Split a full reply string into speakable sentence chunks."""
    chunker = SentenceChunker(min_chars=min_chars, max_chars=max_chars)
    parts = chunker.push(text or "")
    parts.extend(chunker.flush())
    return parts


@dataclass(frozen=True)
class _QueuedUtterance:
    turn_id: int
    task_id: str
    text: str
    language: str
    reference_monotonic: float


@dataclass(frozen=True)
class _ReadyAudio:
    turn_id: int
    task_id: str
    wav_bytes: bytes
    reference_monotonic: float


class StreamingTTSPlayer:
    """Abortable sentence-by-sentence TTS queue with synth-ahead overlap and turn_id gating.

    Architecture (2 lightweight daemon threads):
      - `_synth_worker`: pulls text sentences, synthesizes WAV bytes via `synthesize_fn`,
        pushes ready audio into `_audio_queue`.
      - `_play_worker`: pulls ready WAV bytes and streams them immediately via `play_fn`,
        so sentence 1 plays WHILE sentence 2+ are still synthesizing!
    """

    def __init__(
        self,
        *,
        synthesize_fn: Callable[[str, str], bytes],
        play_fn: Callable[[bytes, threading.Event], None],
        is_turn_active: Optional[Callable[[int], bool]] = None,
        on_first_audio: Optional[Callable[[int, float], None]] = None,
        on_speaking_change: Optional[Callable[[bool], None]] = None,
        phrase_bank=None,
        reply_cache=None,
        cache_engine_name: str = "default",
        chunk_ms: int = 25,
    ) -> None:
        self._synthesize_fn = synthesize_fn
        self._play_fn = play_fn
        self._is_turn_active = is_turn_active
        self._on_first_audio = on_first_audio
        self._on_speaking_change = on_speaking_change
        self._phrase_bank = phrase_bank
        self._reply_cache = reply_cache
        self._cache_engine_name = cache_engine_name
        self.chunk_ms = max(10, int(chunk_ms))

        self._synth_queue: queue.Queue[Optional[_QueuedUtterance]] = queue.Queue()
        self._audio_queue: queue.Queue[Optional[_ReadyAudio]] = queue.Queue()
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self._active_turn_id: int = 0
        self._first_audio_reported_for: set[int] = set()
        self._synth_worker: Optional[threading.Thread] = None
        self._play_worker: Optional[threading.Thread] = None
        self._is_speaking = False
        self._stopped = False
        self.last_first_audio_ms: Optional[float] = None
        self.last_stop_ms: Optional[float] = None

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._is_speaking

    def start(self) -> None:
        """Start the background synthesis and playback worker threads if not running."""
        with self._lock:
            self._stopped = False
            if not (self._synth_worker and self._synth_worker.is_alive()):
                self._synth_worker = threading.Thread(
                    target=self._synth_loop,
                    name="bujji-tts-synth",
                    daemon=True,
                )
                self._synth_worker.start()
            if not (self._play_worker and self._play_worker.is_alive()):
                self._play_worker = threading.Thread(
                    target=self._play_loop,
                    name="bujji-tts-play",
                    daemon=True,
                )
                self._play_worker.start()

    def begin_turn(self, turn_id: int) -> None:
        """Prepare the streamer for a new turn, clearing previous cancellation flags."""
        self.start()
        with self._lock:
            self._active_turn_id = turn_id
            self._cancel_event = threading.Event()
            self._first_audio_reported_for.discard(turn_id)

    def enqueue(
        self,
        text: str,
        *,
        turn_id: int,
        task_id: str,
        language: str = "en",
        reference_monotonic: Optional[float] = None,
    ) -> bool:
        """Enqueue a sentence for concurrent synthesis & playback if turn_id is still active."""
        cleaned = (text or "").strip()
        if not cleaned or not self._turn_allowed(turn_id):
            return False
        self.start()
        ref = reference_monotonic if reference_monotonic is not None else time.perf_counter()
        self._synth_queue.put(
            _QueuedUtterance(
                turn_id=turn_id,
                task_id=task_id,
                text=cleaned,
                language=language,
                reference_monotonic=ref,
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
        reference_monotonic: Optional[float] = None,
    ) -> int:
        """Consume an LLM token iterable, chunk into sentences, and enqueue incrementally."""
        self.begin_turn(turn_id)
        ref = reference_monotonic if reference_monotonic is not None else time.perf_counter()
        chunker = SentenceChunker(min_chars=min_chars)
        enqueued = 0
        for tok in tokens:
            if (cancel_event is not None and cancel_event.is_set()) or not self._turn_allowed(turn_id):
                break
            for sentence in chunker.push(tok):
                if self.enqueue(
                    sentence,
                    turn_id=turn_id,
                    task_id=task_id,
                    language=language,
                    reference_monotonic=ref,
                ):
                    enqueued += 1

        if (cancel_event is None or not cancel_event.is_set()) and self._turn_allowed(turn_id):
            for tail in chunker.flush():
                if self.enqueue(
                    tail,
                    turn_id=turn_id,
                    task_id=task_id,
                    language=language,
                    reference_monotonic=ref,
                ):
                    enqueued += 1
        return enqueued

    def speak_reply_streaming(
        self,
        text: str,
        *,
        turn_id: int,
        task_id: str,
        language: str = "en",
        endpoint_monotonic: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
        timeout_s: float = 30.0,
        min_chars: int = 8,
    ) -> tuple[bool, Optional[float]]:
        """Split a full reply into sentences, stream with synth-ahead overlap, and wait cleanly.

        Returns (completed_without_cancel, first_audio_ms).
        """
        sentences = split_into_sentences(text, min_chars=min_chars)
        if not sentences:
            return True, None

        self.begin_turn(turn_id)
        ref = endpoint_monotonic if endpoint_monotonic is not None else time.perf_counter()
        done_marker = threading.Event()
        enqueued = 0
        for sent in sentences:
            if (cancel_event is not None and cancel_event.is_set()) or not self._turn_allowed(turn_id):
                break
            if self.enqueue(
                sent,
                turn_id=turn_id,
                task_id=task_id,
                language=language,
                reference_monotonic=ref,
            ):
                enqueued += 1

        if enqueued == 0:
            return False, None

        deadline = time.perf_counter() + timeout_s
        while time.perf_counter() < deadline:
            if (cancel_event is not None and cancel_event.is_set()) or not self._turn_allowed(turn_id):
                self.stop()
                return False, self.last_first_audio_ms
            if self._synth_queue.empty() and self._audio_queue.empty() and not self.is_speaking:
                # Confirm workers finished current item
                if self._in_flight_idle():
                    done_marker.set()
                    break
            time.sleep(0.01)

        completed = done_marker.is_set() and (cancel_event is None or not cancel_event.is_set())
        return completed, self.last_first_audio_ms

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
        """Immediately abort active audio AND drain both synthesis and playback queues."""
        t0 = time.perf_counter()
        with self._lock:
            self._cancel_event.set()
            self._active_turn_id = -1

        drained_synth = self._drain_queue(self._synth_queue)
        drained_audio = self._drain_queue(self._audio_queue)
        stop_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        self.last_stop_ms = stop_ms
        logger.debug(
            "streaming_tts_stop drained_synth=%d drained_audio=%d stop_ms=%.3f",
            drained_synth,
            drained_audio,
            stop_ms,
        )
        return stop_ms

    def shutdown(self, timeout_s: float = 1.0) -> None:
        """Stop playback and cleanly terminate both worker threads."""
        self.stop()
        with self._lock:
            self._stopped = True
            sw = self._synth_worker
            pw = self._play_worker
        self._synth_queue.put(None)
        self._audio_queue.put(None)
        if sw and sw.is_alive():
            sw.join(timeout=timeout_s)
        if pw and pw.is_alive():
            pw.join(timeout=timeout_s)

    def _in_flight_idle(self) -> bool:
        with self._lock:
            return (
                not getattr(self, "_synth_busy", False)
                and not getattr(self, "_play_busy", False)
            )

    @staticmethod
    def _drain_queue(q: queue.Queue) -> int:
        drained = 0
        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                q.put(None)
                break
            drained += 1
        return drained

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

    def _synth_loop(self) -> None:
        while True:
            item = self._synth_queue.get()
            if item is None:
                break
            if not self._turn_allowed(item.turn_id):
                continue

            with self._lock:
                cancel_ev = self._cancel_event
                self._synth_busy = True

            try:
                if cancel_ev.is_set():
                    continue
                wav_bytes = None
                if self._reply_cache is not None:
                    wav_bytes = self._reply_cache.get(
                        item.text, language=item.language, engine=self._cache_engine_name
                    )
                if wav_bytes is None:
                    wav_bytes = self._synthesize_fn(item.text, item.language)
                    if wav_bytes and self._reply_cache is not None:
                        self._reply_cache.put(
                            item.text, wav_bytes, language=item.language, engine=self._cache_engine_name
                        )
                if not wav_bytes or cancel_ev.is_set() or not self._turn_allowed(item.turn_id):
                    continue
                self._audio_queue.put(
                    _ReadyAudio(
                        turn_id=item.turn_id,
                        task_id=item.task_id,
                        wav_bytes=wav_bytes,
                        reference_monotonic=item.reference_monotonic,
                    )
                )
            except Exception as exc:
                err = StreamingTTSError(
                    f"Synthesis failed for turn {item.turn_id}: {exc}",
                    details={"task_id": item.task_id, "language": item.language},
                )
                logger.warning("%s", err.message)
            finally:
                with self._lock:
                    self._synth_busy = False

    def _play_loop(self) -> None:
        while True:
            item = self._audio_queue.get()
            if item is None:
                break
            if not self._turn_allowed(item.turn_id):
                continue

            with self._lock:
                cancel_ev = self._cancel_event
                self._play_busy = True

            try:
                if cancel_ev.is_set():
                    continue

                report_first = False
                with self._lock:
                    if item.turn_id not in self._first_audio_reported_for:
                        self._first_audio_reported_for.add(item.turn_id)
                        report_first = True

                if report_first:
                    latency_ms = round(
                        max(0.0, (time.perf_counter() - item.reference_monotonic) * 1000.0), 3
                    )
                    self.last_first_audio_ms = latency_ms
                    if self._on_first_audio is not None:
                        try:
                            self._on_first_audio(item.turn_id, latency_ms)
                        except Exception:
                            pass

                self._set_speaking(True)
                self._play_fn(item.wav_bytes, cancel_ev)
            except Exception as exc:
                logger.warning(
                    "Streaming TTS playback failed task_id=%s: %s", item.task_id, exc
                )
            finally:
                with self._lock:
                    self._play_busy = False
                if self._audio_queue.empty():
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
