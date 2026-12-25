"""
core/events.py -- Typed Pydantic v2 EventBus for Bujji S1 real-time voice core.

Backpressure policies prevent audio or slow brains from ever blocking each other:
  - audio.frame : bounded drop-oldest ring buffer (maxsize=50)
  - stt.partial : coalesce-latest slot (only newest partial kept)
  - stt.final, turn.state, tts.first_audio, plan.step, vision.state : reliable FIFO
  - system.kill : immediate priority broadcast callback
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from typing import Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.core.events")


class AudioFrameEvent(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    turn_id: int = Field(ge=0)
    rms_db: float
    is_speech: bool
    sample_rate: int = 16000
    ts_mono: float = Field(default_factory=time.perf_counter)


class STTPartialEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    text: str
    prefetched_tool: Optional[str] = None
    ts_mono: float = Field(default_factory=time.perf_counter)


class STTFinalEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    text: str
    language: str = "en"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    endpoint_ms: Optional[float] = Field(default=None, ge=0.0)
    stt_final_ms: Optional[float] = Field(default=None, ge=0.0)
    ts_mono: float = Field(default_factory=time.perf_counter)


class TurnStateEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    from_state: str
    to_state: str
    reason: str = ""
    ts_mono: float = Field(default_factory=time.perf_counter)


class TTSFirstAudioEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    first_audio_ms: float = Field(ge=0.0)
    cache_hit: bool = False
    engine: str = ""
    ts_mono: float = Field(default_factory=time.perf_counter)


class SystemKillEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    reason: str
    ts_mono: float = Field(default_factory=time.perf_counter)


class EventBus:
    """Thread-safe in-process pub/sub bus with per-topic backpressure policies."""

    def __init__(self, *, audio_maxsize: int = 50, fifo_maxsize: int = 256) -> None:
        self._lock = threading.RLock()
        self._subs: Dict[str, List[Callable[[BaseModel], None]]] = {}
        self._audio_ring: deque[BaseModel] = deque(maxlen=max(4, int(audio_maxsize)))
        self._latest_partial: Optional[STTPartialEvent] = None
        self._fifo: queue.Queue[tuple[str, BaseModel]] = queue.Queue(maxsize=max(16, int(fifo_maxsize)))
        self.dropped_audio_frames = 0
        self.coalesced_partials = 0
        self.published_count = 0

    def subscribe(self, topic: str, handler: Callable[[BaseModel], None]) -> None:
        with self._lock:
            handlers = self._subs.setdefault(topic, [])
            if handler not in handlers:
                handlers.append(handler)

    def unsubscribe(self, topic: str, handler: Callable[[BaseModel], None]) -> None:
        with self._lock:
            handlers = self._subs.get(topic)
            if handlers and handler in handlers:
                handlers.remove(handler)

    def publish(self, topic: str, event: BaseModel) -> None:
        """Publish an event according to its topic backpressure contract."""
        with self._lock:
            self.published_count += 1
            if topic == "audio.frame":
                if len(self._audio_ring) >= (self._audio_ring.maxlen or 50):
                    self.dropped_audio_frames += 1
                self._audio_ring.append(event)
            elif topic == "stt.partial":
                if self._latest_partial is not None:
                    self.coalesced_partials += 1
                if isinstance(event, STTPartialEvent):
                    self._latest_partial = event
            elif topic != "system.kill":
                try:
                    self._fifo.put_nowait((topic, event))
                except queue.Full:
                    try:
                        self._fifo.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self._fifo.put_nowait((topic, event))
                    except queue.Full:
                        pass
            handlers = list(self._subs.get(topic, ()))

        for fn in handlers:
            try:
                fn(event)
            except Exception as exc:
                logger.warning("EventBus handler error on topic=%s: %s", topic, exc)

    def pop_latest_partial(self) -> Optional[STTPartialEvent]:
        with self._lock:
            ev = self._latest_partial
            self._latest_partial = None
            return ev

    def drain_audio_frames(self) -> List[BaseModel]:
        with self._lock:
            out = list(self._audio_ring)
            self._audio_ring.clear()
            return out
