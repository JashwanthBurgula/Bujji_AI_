"""
voice/runtime.py -- Strangler-fig S1 real-time streaming voice runtime.

Activated ONLY when `BUJJI_S1_STREAMING=true` (default `false` so existing voice loop
behaviour and rollback remain 100% intact).

Wires together:
  - EventBus (`core.events`) with typed Pydantic v2 events and per-topic backpressure
  - TurnManager (`voice.turn_manager`) state machine & SQLite TurnMetricsStore
  - WASAPILoopbackAEC (`stt.aec`) feeding echo-cancelled frames to LiveBargeInMonitor
  - Optional VoskPartialAdapter pushing `stt.partial` to Orb + read-only intent prefetch
    (NEVER executes actions on partial transcripts)
  - HedgedLLMStreamer (`llm.hedged_stream`): Gemini SSE primary hedged at 1.8s to warm
    local Ollama `qwen2.5:3b`, piped straight into `StreamingTTSPlayer.stream_tokens()`
    with `ReplyAudioCache` (`min_chars=8`)
  - Emits `TTSFirstAudioEvent` and persists measured per-stage latencies
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import numpy as np

from core.events import (
    EventBus,
    STTFinalEvent,
    STTPartialEvent,
    SystemKillEvent,
    TTSFirstAudioEvent,
    TurnStateEvent,
)
from llm.hedged_stream import (
    BREVITY_SYSTEM_PROMPT,
    HedgedLLMStreamer,
    get_hedge_ms,
    warmup_ollama_async,
)
from stt.aec import WASAPILoopbackAEC, rms_dbfs
from stt.streaming import LiveBargeInMonitor, VoskPartialAdapter
from tts.reply_cache import ReplyAudioCache
from tts.streamer import StreamingTTSPlayer, play_wav_bytes_interruptible
from voice.contracts import TurnState
from voice.metrics_store import TurnMetricsStore
from voice.turn_manager import TurnManager

logger = logging.getLogger("bujji.voice.runtime")

_DEFAULT_VOSK_REL = Path("models") / "vosk-model-small-en-in"
# Verified in vosk-model-small-en-in dictionary ('bujji' itself is OOV and silently ignored by Vosk!)
_WAKE_BARGE_ALIASES = ("boogie", "bogie", "buggy", "pudgy", "budge")
_BARGE_KEYWORDS = _WAKE_BARGE_ALIASES + ("stop", "wait", "cancel", "pause")
_BARGE_KEYWORD_GRAMMAR = (
    '["boogie", "bogie", "buggy", "pudgy", "budge", "stop", "wait", "cancel", "pause", "[unk]"]'
)
_RESUME_PHRASES = frozenset({
    "continue", "resume", "go on", "keep going", "carry on",
    "continue please", "please continue", "resume please", "please resume",
    "go ahead continue",
})


def canonicalize_barge_keyword(raw_kw: str) -> str:
    """Map Vosk phonetic alias ('boogie'/'buggy'/'pudgy'...) back to canonical 'bujji'."""
    tok = (raw_kw or "").strip().lower()
    if tok in _WAKE_BARGE_ALIASES:
        return "bujji"
    return tok


def is_resume_command(text: str) -> bool:
    """True when the operator asks Bujji to resume a paused reply or task."""
    import re as _re

    cleaned = _re.sub(r"[.,!?;:]+", "", (text or "").strip().lower())
    cleaned = _re.sub(r"\s+", " ", cleaned)
    return cleaned in _RESUME_PHRASES


def get_operator_ack_phrase() -> str:
    """Build crisp pause acknowledgement using configured OWNER_NAME."""
    owner = (
        os.environ.get("OWNER_NAME", "").strip()
        or os.environ.get("BUJJI_DEFAULT_USER", "").strip()
        or "Jashwanth"
    )
    if owner.lower() in {"your-name-here", "user", "default"}:
        return "Yes? I'm listening."
    return f"Yes, {owner}?"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def load_vosk_keyword_checker(model_path: Optional[Path] = None) -> Optional[Callable[[np.ndarray, int], Optional[str]]]:
    """Build a lightweight restricted-grammar Vosk spotter for barge-in keywords.

    Only invoked when a sustained AEC-cleaned energy burst clears the residual echo margin.
    Returns matched keyword string or None; returns None factory if Vosk/model unavailable.
    """
    path = model_path or resolve_vosk_model_path()
    if path is None:
        return None
    try:
        import json as _json
        from vosk import KaldiRecognizer, Model

        model = Model(str(path))
    except Exception as exc:
        logger.debug("Vosk barge keyword spotter unavailable: %s", exc)
        return None

    lock = threading.Lock()

    def _spot(audio_f32: np.ndarray, sample_rate: int = 16000) -> Optional[str]:
        if audio_f32 is None or len(audio_f32) == 0:
            return None
        pcm16 = (np.clip(audio_f32, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        with lock:
            rec = KaldiRecognizer(model, sample_rate, _BARGE_KEYWORD_GRAMMAR)
            rec.AcceptWaveform(pcm16)
            data = _json.loads(rec.FinalResult())
            txt = str(data.get("text", "")).strip().lower()
        for kw in _BARGE_KEYWORDS:
            if kw in txt.split():
                return canonicalize_barge_keyword(kw)
        return None

    return _spot


class BargeInGate:
    """Strict echo-safe barge-in gate for laptop speakers.

    Guarantees:
      1. NEVER fires outside TurnState.SPEAKING or before first_audio is emitted.
      2. Respects a post-first_audio speaker-onset grace window (default 350 ms).
      3. Requires `min_consecutive_frames` (default 8 = 320 ms) sustained energy ABOVE
         `max(rms_threshold_db, ref_rms_db - erle_db + echo_margin_db)`.
      4. When `require_keyword=True` (laptop speaker default), confirms a barge-in keyword
         ('stop', 'bujji', 'wait', 'aapu', 'cancel') on the AEC-cleaned burst.
      5. Logs ERLE + mic/ref/cleaned RMS + streak + keyword decision on candidate frames.
    """

    def __init__(
        self,
        *,
        turn_manager: TurnManager,
        aec: Optional[WASAPILoopbackAEC] = None,
        rms_threshold_db: Optional[float] = None,
        min_consecutive_frames: Optional[int] = None,
        grace_ms: Optional[float] = None,
        echo_margin_db: float = 8.0,
        require_keyword: Optional[bool] = None,
        keyword_checker: Optional[Callable[[np.ndarray, int], Optional[str]]] = None,
        sample_rate: int = 16000,
    ) -> None:
        self.turn_manager = turn_manager
        self.aec = aec
        self.sample_rate = sample_rate
        self.rms_threshold_db = _env_float("BARGE_IN_RMS_DB", -30.0) if rms_threshold_db is None else float(rms_threshold_db)
        self.min_consecutive_frames = (
            max(1, _env_int("BARGE_IN_MIN_FRAMES", 8))
            if min_consecutive_frames is None
            else max(1, int(min_consecutive_frames))
        )
        self.grace_ms = _env_float("BUJJI_BARGE_GRACE_MS", 350.0) if grace_ms is None else max(0.0, float(grace_ms))
        self.echo_margin_db = float(echo_margin_db)
        self.require_keyword = (
            _env_bool("BUJJI_BARGE_REQUIRE_KEYWORD", True)
            if require_keyword is None
            else bool(require_keyword)
        )
        self._keyword_checker = keyword_checker
        self._first_audio_mono: Optional[float] = None
        self._streak = 0
        self._burst: deque[np.ndarray] = deque(maxlen=max(16, self.min_consecutive_frames * 3))
        self._lock = threading.Lock()
        self.last_keyword: Optional[str] = None

    def reset_turn(self) -> None:
        with self._lock:
            self._first_audio_mono = None
            self._streak = 0
            self._burst.clear()
            self.last_keyword = None

    def mark_first_audio(self, ts_mono: Optional[float] = None) -> None:
        with self._lock:
            self._first_audio_mono = time.perf_counter() if ts_mono is None else float(ts_mono)
            self._streak = 0
            self._burst.clear()

    def evaluate_frame(self, cleaned_frame: np.ndarray) -> bool:
        """Return True ONLY when all safety, echo-margin, duration, and keyword gates pass.

        - IDLE / LISTENING / THINKING: NEVER triggers (0 self-interrupts).
        - SPEAKING: requires first_audio + grace_ms + echo margin + duration + keyword (when enabled).
        - ACTING: keyword-ONLY interrupt ('bujji'/'stop'/'wait'/'cancel'/'pause') so long tools
          pause cleanly when called without ever firing on room noise.
        """
        state = self.turn_manager.state
        with self._lock:
            first_mono = self._first_audio_mono

        if state == TurnState.SPEAKING:
            after_fa = first_mono is not None
            if not after_fa:
                with self._lock:
                    self._streak = 0
                    self._burst.clear()
                return False
            elapsed_ms = (time.perf_counter() - first_mono) * 1000.0
            if elapsed_ms < self.grace_ms:
                with self._lock:
                    self._streak = 0
                    self._burst.clear()
                return False
            require_kw_now = self.require_keyword
        elif state == TurnState.ACTING:
            after_fa = False
            # Always require explicit keyword during ACTING tasks (never raw noise!)
            require_kw_now = True
        else:
            with self._lock:
                self._streak = 0
                self._burst.clear()
            return False

        cleaned_db = self.aec.last_cleaned_rms_db if self.aec is not None else rms_dbfs(cleaned_frame)
        mic_db = self.aec.last_mic_rms_db if self.aec is not None else cleaned_db
        ref_db = self.aec.last_ref_rms_db if self.aec is not None else -120.0
        erle_db = self.aec.last_erle_db if self.aec is not None else 0.0

        echo_floor_db = (ref_db - erle_db + self.echo_margin_db) if ref_db > -60.0 else -120.0
        effective_thresh_db = max(self.rms_threshold_db, echo_floor_db)

        if cleaned_db < effective_thresh_db:
            with self._lock:
                if self._streak >= 3:
                    logger.info(
                        "barge_decision state=%s after_first_audio=%s erle_db=%.1f mic_db=%.1f "
                        "cleaned_db=%.1f ref_db=%.1f streak=%d keyword=none triggered=False",
                        state.value, after_fa, erle_db, mic_db, cleaned_db, ref_db, self._streak,
                    )
                self._streak = 0
                self._burst.clear()
            return False

        with self._lock:
            self._streak += 1
            self._burst.append(np.asarray(cleaned_frame, dtype=np.float32).reshape(-1))
            streak = self._streak
            if streak < self.min_consecutive_frames:
                return False
            burst_audio = np.concatenate(list(self._burst)) if self._burst else np.zeros(0, dtype=np.float32)

        kw_result = "skipped"
        triggered = True
        if require_kw_now:
            if self._keyword_checker is not None:
                matched = self._keyword_checker(burst_audio, self.sample_rate)
                kw_result = matched or "no_match"
                triggered = matched is not None
                self.last_keyword = matched
            else:
                # During ACTING without keyword spotter, fail closed (never interrupt blindly)
                if state == TurnState.ACTING:
                    kw_result = "unavailable_acting_blocked"
                    triggered = False
                else:
                    strong_thresh = effective_thresh_db + 10.0
                    kw_result = "unavailable_strict_db"
                    triggered = cleaned_db >= strong_thresh

        logger.info(
            "barge_decision state=%s after_first_audio=%s erle_db=%.1f mic_db=%.1f "
            "cleaned_db=%.1f ref_db=%.1f streak=%d keyword=%s triggered=%s",
            state.value, after_fa, erle_db, mic_db, cleaned_db, ref_db, streak, kw_result, triggered,
        )
        if not triggered:
            with self._lock:
                self._streak = 0
                self._burst.clear()
        return triggered


def s1_streaming_enabled() -> bool:
    """True only when BUJJI_S1_STREAMING feature flag is explicitly enabled."""
    raw = os.environ.get("BUJJI_S1_STREAMING")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    try:
        from config.settings import settings

        return bool(getattr(settings, "BUJJI_S1_STREAMING", False))
    except Exception:
        return False


def resolve_vosk_model_path() -> Optional[Path]:
    """Return configured or bundled Vosk EN model path if present on disk, else None."""
    env_override = os.environ.get("BUJJI_VOSK_MODEL_PATH", "").strip()
    if env_override:
        p = Path(env_override).expanduser()
        return p if p.is_dir() else None
    backend_dir = Path(__file__).resolve().parent.parent
    candidate = backend_dir / _DEFAULT_VOSK_REL
    return candidate if candidate.is_dir() else None


def intent_prefetch_readonly(partial_text: str, tool_router: Any = None) -> Optional[str]:
    """Read-only fast-path tool name prediction for partial transcripts.

    Never executes a tool handler — only inspects compiled regex patterns so the UI/logs
    can observe likely routing intent ahead of endpointing.
    """
    text = (partial_text or "").strip().lower()
    if not text or tool_router is None:
        return None
    tools = getattr(tool_router, "_tools", None)
    if not tools:
        return None
    for tool in tools:
        patterns = getattr(tool, "_compiled", None) or ()
        for pat in patterns:
            try:
                if pat.search(text):
                    return str(getattr(tool, "name", "") or "") or None
            except Exception:
                continue
    return None


def _build_default_primary_stream_fn(
    llm: Any,
    *,
    history: Optional[list[dict[str, Any]]] = None,
    extra_context: str = "",
    detected_language: str = "en",
) -> Callable[[str, threading.Event], Iterator[str]]:
    """Adapt GeminiLLM.stream_generate (or fallback single-shot generate) to HedgedLLMStreamer."""
    stream_fn = getattr(llm, "stream_generate", None)

    def _run(prompt: str, cancel_event: threading.Event) -> Iterator[str]:
        if callable(stream_fn):
            for tok in stream_fn(
                prompt,
                history=history,
                extra_context=extra_context,
                detected_language=detected_language,
                cancel_event=cancel_event,
            ):
                if cancel_event.is_set():
                    return
                if tok:
                    yield tok
            return
        reply = llm.generate(
            user_message=prompt,
            history=history,
            extra_context=extra_context,
            tool_result=None,
            tool_name=None,
            detected_language=detected_language,
        )
        if not cancel_event.is_set() and reply:
            yield str(reply)

    return _run


class RealtimeVoiceRuntime:
    """S1 strangler-fig runtime coordinating EventBus, AEC barge-in, partials, and hedged TTS."""

    def __init__(
        self,
        *,
        llm: Any,
        synthesize_fn: Callable[[str, str], bytes],
        play_fn: Optional[Callable[[bytes, threading.Event], Any]] = None,
        orb: Any = None,
        tool_router: Any = None,
        metrics_store: Optional[TurnMetricsStore] = None,
        event_bus: Optional[EventBus] = None,
        aec: Optional[WASAPILoopbackAEC] = None,
        partial_adapter: Any = None,
        hedge_stream_fn: Optional[Callable[[str, threading.Event], Iterator[str]]] = None,
        hedge_delay_ms: Optional[float] = None,
        silence_timeout_s: float = 60.0,
        cache_engine_name: str = "edge",
        barge_in_rms_db: Optional[float] = None,
        barge_in_min_frames: Optional[int] = None,
        barge_grace_ms: Optional[float] = None,
        barge_require_keyword: Optional[bool] = None,
        keyword_checker: Optional[Callable[[np.ndarray, int], Optional[str]]] = None,
        stream_factory: Optional[Callable] = None,
    ) -> None:
        self.event_bus = event_bus or EventBus()
        self.orb = orb
        self.tool_router = tool_router
        self.llm = llm
        self._hedge_stream_fn = hedge_stream_fn
        self._hedge_delay_ms = get_hedge_ms() if hedge_delay_ms is None else float(hedge_delay_ms)
        self._cache_engine_name = cache_engine_name
        self._killed = threading.Event()
        self._in_stream_chat = False
        self.last_spoken_reply: str = ""
        self.last_spoke_at_mono: Optional[float] = None
        self.post_tts_cooldown_ms: float = max(0.0, _env_float("BUJJI_POST_TTS_COOLDOWN_MS", 650.0))
        self._paused_reply: str = ""
        self._paused_task: str = ""
        self._last_interrupt_keyword: Optional[str] = None
        self.last_stop_latency_ms: Optional[float] = None
        self._cancel_record_event = threading.Event()
        from voice.steering import PartialActionGate

        self.partial_gate = PartialActionGate()

        db_override = os.environ.get("TURN_METRICS_DB_PATH", "").strip() or None
        self.metrics_store = metrics_store or TurnMetricsStore(db_path=db_override)
        self.reply_cache = ReplyAudioCache(max_entries=64, max_chars=160)
        self.aec = aec or WASAPILoopbackAEC()
        self._partial_adapter = partial_adapter
        self._last_partial_text = ""
        self._last_first_partial_ms: Optional[float] = None
        self._last_prefetched_tool: Optional[str] = None
        self._turn_start_mono: float = time.perf_counter()

        self.tts_streamer: Optional[StreamingTTSPlayer] = None

        def _on_state(ev: Any) -> None:
            self.event_bus.publish(
                "turn.state",
                TurnStateEvent(
                    turn_id=ev.turn_id,
                    task_id=ev.task_id,
                    from_state=ev.from_state.value,
                    to_state=ev.to_state.value,
                    reason=ev.reason,
                ),
            )
            if self.orb is not None:
                level = 0.25 if ev.to_state in (TurnState.LISTENING, TurnState.SPEAKING) else 0.0
                try:
                    self.orb.send(ev.to_state.value, level)
                except Exception:
                    pass

        def _cancel_output() -> None:
            if self.tts_streamer is not None:
                self.tts_streamer.stop()

        self.turn_manager = TurnManager(
            silence_timeout_s=silence_timeout_s,
            metrics_store=self.metrics_store,
            on_state_change=_on_state,
            on_cancel_output=_cancel_output,
        )

        def _on_first_audio(tid: int, ms: float) -> None:
            if not self.turn_manager.is_turn_active(tid):
                return
            if self.turn_manager.state != TurnState.SPEAKING and self.turn_manager.session_active:
                try:
                    self.turn_manager.transition(TurnState.SPEAKING, reason="first_audio_sent")
                except Exception:
                    pass
            self.barge_in_gate.mark_first_audio()
            if self._in_stream_chat:
                self.aec.start()
                self.barge_in_monitor.start()
            self.turn_manager.record_stage_latency("first_audio_ms", ms)
            self.event_bus.publish(
                "tts.first_audio",
                TTSFirstAudioEvent(
                    turn_id=tid,
                    task_id=self.turn_manager.active_task_id,
                    first_audio_ms=ms,
                    cache_hit=False,
                    engine=self._cache_engine_name,
                ),
            )

        self.barge_in_gate = BargeInGate(
            turn_manager=self.turn_manager,
            aec=self.aec,
            rms_threshold_db=barge_in_rms_db,
            min_consecutive_frames=barge_in_min_frames,
            grace_ms=barge_grace_ms,
            require_keyword=barge_require_keyword,
            keyword_checker=keyword_checker,
        )

        self.tts_streamer = StreamingTTSPlayer(
            synthesize_fn=synthesize_fn,
            play_fn=play_fn or (lambda wav, ev: play_wav_bytes_interruptible(wav, ev)),
            is_turn_active=self.turn_manager.is_turn_active,
            reply_cache=self.reply_cache,
            cache_engine_name=self._cache_engine_name,
            on_first_audio=_on_first_audio,
            on_speaking_change=(
                (lambda active: self.orb.send("speaking" if active else "listening", 0.35 if active else 0.15))
                if self.orb is not None
                else None
            ),
        )

        def _barge_in_cb(_ts_mono: float) -> None:
            if self._killed.is_set():
                return
            # Strict invariant: pause only on SPEAKING (after grace) or keyword-verified ACTING
            if self.turn_manager.state not in (TurnState.SPEAKING, TurnState.ACTING):
                return
            kw = self.barge_in_gate.last_keyword or "stop"
            self._last_interrupt_keyword = kw
            if self.last_spoken_reply and self.turn_manager.state == TurnState.SPEAKING:
                self._paused_reply = self.last_spoken_reply
            self.turn_manager.handle_barge_in(reason=f"keyword_{kw}")

        self.barge_in_monitor = LiveBargeInMonitor(
            on_barge_in=_barge_in_cb,
            rms_threshold_db=self.barge_in_gate.rms_threshold_db,
            min_consecutive_frames=self.barge_in_gate.min_consecutive_frames,
            stream_factory=stream_factory,
            frame_processor=self.aec.process_mic_frame,
            on_frame=self.barge_in_gate.evaluate_frame,
        )

        self.event_bus.subscribe("system.kill", self._handle_kill_event)

    def _handle_kill_event(self, _ev: Any) -> None:
        self._killed.set()
        self._cancel_record_event.set()
        if self.tts_streamer is not None:
            self.tts_streamer.stop()
        self.barge_in_monitor.stop()
        self.aec.stop()
        # Seam 3: Forward typed kill event to Agent Kernel when BUJJI_KERNEL=true.
        try:
            from kernel_bridge.client import KernelClient, is_kernel_enabled

            if is_kernel_enabled():
                KernelClient(timeout_s=0.5).cancel(reason=str(getattr(_ev, "reason", "operator_kill")))
        except Exception:
            pass

    def kill(self, reason: str = "operator_kill") -> None:
        """Broadcast immediate stop across bus, TTS, barge-in monitor, and AEC."""
        self.event_bus.publish("system.kill", SystemKillEvent(reason=reason))
        if self.turn_manager.session_active:
            self.turn_manager.close_session(reason=reason)

    def begin_partial_turn(self) -> None:
        """Reset partial tracking timers before capturing a new utterance."""
        self._cancel_record_event.clear()
        self.partial_gate.reset_turn(self.turn_manager.active_turn_id)
        self._last_partial_text = ""
        self._last_first_partial_ms = None
        self._last_prefetched_tool = None
        self._turn_start_mono = time.perf_counter()
        if self._partial_adapter is not None:
            try:
                self._partial_adapter.reset()
            except Exception:
                pass

    def feed_audio_chunk(self, mic_frame: np.ndarray, sample_rate: int = 16000) -> Optional[STTPartialEvent]:
        """Run AEC cleanup, barge-in check, and Vosk partial emission + read-only prefetch."""
        cleaned = self.aec.process_mic_frame(mic_frame)
        if self.turn_manager.state in (TurnState.SPEAKING, TurnState.THINKING, TurnState.ACTING):
            self.barge_in_monitor.feed_audio(cleaned)

        if self._partial_adapter is None or self._killed.is_set():
            return None
        try:
            text = self._partial_adapter.accept_chunk(cleaned, sample_rate)
        except Exception as exc:
            logger.debug("Partial STT chunk skipped: %s", exc)
            return None

        partial = (text or "").strip()
        if not partial or partial == self._last_partial_text:
            return None
        self._last_partial_text = partial
        self.partial_gate.record_partial(partial, turn_id=self.turn_manager.active_turn_id)
        if self._last_first_partial_ms is None:
            self._last_first_partial_ms = round((time.perf_counter() - self._turn_start_mono) * 1000.0, 2)
            self.turn_manager.record_stage_latency("first_partial_ms", self._last_first_partial_ms)

        prefetched = intent_prefetch_readonly(partial, self.tool_router)
        self._last_prefetched_tool = prefetched
        ev = STTPartialEvent(
            turn_id=self.turn_manager.active_turn_id,
            task_id=self.turn_manager.active_task_id,
            text=partial,
            prefetched_tool=prefetched,
        )
        self.event_bus.publish("stt.partial", ev)
        if self.orb is not None and hasattr(self.orb, "send_transcript"):
            try:
                self.orb.send_transcript(partial, is_final=False, turn_id=ev.turn_id)
            except Exception:
                pass
        return ev

    def publish_final_stt(
        self,
        *,
        text: str,
        language: str,
        confidence: float,
        endpoint_ms: Optional[float] = None,
        stt_final_ms: Optional[float] = None,
    ) -> STTFinalEvent:
        """Emit typed STTFinalEvent and push final transcript to Orb + TurnMetrics."""
        tid = self.turn_manager.active_turn_id
        task_id = self.turn_manager.active_task_id
        if endpoint_ms is not None:
            self.turn_manager.record_stage_latency("endpoint_ms", endpoint_ms)
        if stt_final_ms is not None:
            self.turn_manager.record_stage_latency("stt_final_ms", stt_final_ms)
        ev = STTFinalEvent(
            turn_id=tid,
            task_id=task_id,
            text=self.partial_gate.finalize(text),
            language=language,
            confidence=max(0.0, min(1.0, float(confidence))),
            endpoint_ms=endpoint_ms,
            stt_final_ms=stt_final_ms,
        )
        self.event_bus.publish("stt.final", ev)
        if self.orb is not None and hasattr(self.orb, "send_transcript"):
            try:
                self.orb.send_transcript(text, is_final=True, turn_id=tid)
            except Exception:
                pass
        return ev

    def pause_for_wake(self, matched_word: str, conf: float = 1.0, peak_amp: int = 0) -> bool:
        """Immediately pause active SPEAKING or ACTING work when VoskWakeEngine hears 'Bujji'.

        Verified live at 18:47:05: VoskWakeEngine detected 'pudgy' (conf=1.00, peak_amp=10992)
        during speaker playback while raw RMS gating dropped the frame below -22 dB.
        """
        if self._killed.is_set() or conf < 0.80:
            return False
        state = self.turn_manager.state
        if state not in (TurnState.SPEAKING, TurnState.ACTING):
            return False
        if self.last_spoken_reply and state == TurnState.SPEAKING:
            self._paused_reply = self.last_spoken_reply
        self._last_interrupt_keyword = "bujji"
        ev = self.turn_manager.handle_barge_in(reason="wake_bujji")
        # Seam 3: Forward cancel to Agent Kernel when BUJJI_KERNEL=true.
        try:
            from kernel_bridge.client import KernelClient, is_kernel_enabled

            if is_kernel_enabled():
                KernelClient(timeout_s=0.5).cancel(reason="wake_bujji")
        except Exception:
            pass
        logger.info(
            "wake_interrupt_pause word=%s conf=%.2f peak=%d prev_state=%s stop_ms=%.2f",
            matched_word,
            conf,
            peak_amp,
            state.value,
            ev.stop_latency_ms or 0.0,
        )
        return True

    def handle_steering(self, final_text: str):
        """Handle K2 stop / change / continue steering on a finalized utterance."""
        from voice.steering import SteeringAction, SteeringDecision, classify_steering, measure_stop_dispatch

        dec = classify_steering(final_text)
        if dec.action == SteeringAction.STOP:
            def _cancel() -> None:
                self._cancel_record_event.set()
                if self.tts_streamer is not None:
                    self.tts_streamer.stop()
                self.pop_paused_context()
                try:
                    from kernel_bridge.client import KernelClient, is_kernel_enabled

                    if is_kernel_enabled():
                        KernelClient(timeout_s=0.5).cancel(reason="steering_stop")
                except Exception:
                    pass

            ms = measure_stop_dispatch(_cancel)
            self.last_stop_latency_ms = ms
            return SteeringDecision(
                action=SteeringAction.STOP,
                original_text=dec.original_text,
                stop_latency_ms=ms,
                reason=dec.reason,
            )

        if dec.action == SteeringAction.CHANGE:
            self._cancel_record_event.set()
            if self.tts_streamer is not None:
                self.tts_streamer.stop()
            self.save_paused_context(task_text=dec.replacement_text)
            return dec

        return dec

    def save_paused_context(self, *, reply_text: str = "", task_text: str = "") -> None:
        if reply_text:
            self._paused_reply = reply_text.strip()
        if task_text:
            self._paused_task = task_text.strip()

    def has_paused_context(self) -> bool:
        return bool(self._paused_reply or self._paused_task)

    def pop_paused_context(self) -> tuple[str, str]:
        r, t = self._paused_reply, self._paused_task
        self._paused_reply = ""
        self._paused_task = ""
        return r, t

    def consume_interrupt_keyword(self) -> Optional[str]:
        kw = self._last_interrupt_keyword
        self._last_interrupt_keyword = None
        return kw

    def record_spoken_reply(self, text: str) -> None:
        """Remember the last spoken reply so low-confidence speaker echo tails can be rejected."""
        cleaned = (text or "").strip()
        if cleaned:
            self.last_spoken_reply = cleaned
            self.last_spoke_at_mono = time.perf_counter()

    def is_echo_tail(
        self,
        transcript: str,
        confidence: Optional[float],
        *,
        overlap_threshold: float = 0.40,
        max_conf: float = 0.55,
        window_s: float = 12.0,
    ) -> tuple[bool, float]:
        """Detect low-confidence speaker echo tails overlapping Bujji's last spoken reply."""
        if not self.last_spoken_reply:
            return False, 0.0
        if self.last_spoke_at_mono is not None and (time.perf_counter() - self.last_spoke_at_mono) > window_s:
            return False, 0.0
        conf = 0.0 if confidence is None else float(confidence)
        if conf >= max_conf:
            return False, 0.0
        import re as _re

        tok_re = _re.compile(r"[a-z0-9]+")
        hyp_toks = set(tok_re.findall((transcript or "").lower()))
        ref_toks = set(tok_re.findall(self.last_spoken_reply.lower()))
        # Filter trivial 1-char tokens so noise doesn't falsely match
        hyp_toks = {t for t in hyp_toks if len(t) > 1}
        ref_toks = {t for t in ref_toks if len(t) > 1}
        if not hyp_toks or not ref_toks:
            return False, 0.0
        overlap = len(hyp_toks & ref_toks) / float(len(hyp_toks))
        if overlap >= overlap_threshold:
            logger.info(
                "echo_tail_rejected conf=%.2f overlap=%.2f text=%r",
                conf,
                overlap,
                (transcript or "")[:80],
            )
            return True, round(overlap, 3)
        return False, round(overlap, 3)

    def wait_post_tts_cooldown(self) -> float:
        """Sleep briefly after TTS playback so speaker/room tail decays before recorder arms."""
        if self.last_spoke_at_mono is None or self.post_tts_cooldown_ms <= 0.0:
            return 0.0
        elapsed_ms = (time.perf_counter() - self.last_spoke_at_mono) * 1000.0
        remaining_ms = self.post_tts_cooldown_ms - elapsed_ms
        if remaining_ms > 0.0:
            time.sleep(remaining_ms / 1000.0)
            return round(remaining_ms, 1)
        return 0.0

    def stream_chat_and_speak(
        self,
        prompt: str,
        *,
        language: str = "en",
        system_prompt: str = "",
        history: Optional[list[dict[str, Any]]] = None,
        extra_context: str = "",
        endpoint_monotonic: Optional[float] = None,
        cancel_event: Optional[threading.Event] = None,
        min_chars: int = 8,
    ) -> tuple[str, str, Optional[float]]:
        """Stream Gemini SSE (hedged at 1.8s to warm Ollama 3B) straight into StreamingTTSPlayer.

        Returns `(full_reply, winner_provider, llm_first_token_ms)`.
        """
        assert self.tts_streamer is not None
        ref = endpoint_monotonic if endpoint_monotonic is not None else time.perf_counter()
        active_cancel = cancel_event or (
            self.turn_manager.active_token.cancel_event
            if self.turn_manager.active_token is not None
            else threading.Event()
        )
        primary_fn = _build_default_primary_stream_fn(
            self.llm,
            history=history,
            extra_context=extra_context,
            detected_language=language,
        )
        streamer = HedgedLLMStreamer(
            primary_stream_fn=primary_fn,
            hedge_stream_fn=self._hedge_stream_fn,
            hedge_delay_ms=self._hedge_delay_ms,
        )

        collected: list[str] = []

        def _on_ft(source: str, ft_ms: float) -> None:
            self.turn_manager.record_stage_latency("llm_first_token_ms", ft_ms)
            logger.info(
                "s1_llm_first_token task_id=%s winner=%s first_token_ms=%.1f",
                self.turn_manager.active_task_id,
                source,
                ft_ms,
            )

        def _tee_tokens() -> Iterator[str]:
            for tok in streamer.stream(
                prompt,
                system_prompt=(system_prompt or "").strip() or BREVITY_SYSTEM_PROMPT,
                cancel_event=active_cancel,
                on_first_token=_on_ft,
            ):
                if active_cancel.is_set():
                    break
                collected.append(tok)
                yield tok

        self.barge_in_gate.reset_turn()
        self._in_stream_chat = True
        try:
            self.tts_streamer.stream_tokens(
                _tee_tokens(),
                turn_id=self.turn_manager.active_turn_id,
                task_id=self.turn_manager.active_task_id,
                language=language,
                cancel_event=active_cancel,
                min_chars=min_chars,
                reference_monotonic=ref,
            )
            # Wait briefly for queued synthesis + playback to drain unless cancelled
            deadline = time.perf_counter() + 30.0
            while time.perf_counter() < deadline:
                if active_cancel.is_set() or not self.turn_manager.is_turn_active(
                    self.turn_manager.active_turn_id
                ):
                    self.tts_streamer.stop()
                    break
                if (
                    self.tts_streamer._synth_queue.empty()
                    and self.tts_streamer._audio_queue.empty()
                    and not self.tts_streamer.is_speaking
                    and self.tts_streamer._in_flight_idle()
                ):
                    break
                time.sleep(0.01)
        finally:
            self._in_stream_chat = False
            self.barge_in_monitor.stop()
            self.aec.stop()
            self.barge_in_gate.reset_turn()

        full_reply = "".join(collected).strip()
        if full_reply:
            self.record_spoken_reply(full_reply)
        return full_reply, streamer.last_winner, streamer.last_first_token_ms

    def shutdown(self) -> None:
        self.barge_in_monitor.stop()
        self.aec.stop()
        if self.tts_streamer is not None:
            self.tts_streamer.shutdown()
        if self.turn_manager.session_active:
            self.turn_manager.close_session(reason="runtime_shutdown")


def run_s1_continuous_session(
    *,
    detector: Any,
    recorder: Any,
    orb: Any,
    greeting_bytes: Optional[bytes],
    stt: Any,
    llm: Any,
    tts_manager: Any,
    speaker: Any,
    turn_start: int,
    debug_timing: bool,
    session: Any,
    summariser: Any,
    ltm: Any,
    in_wake_session: threading.Event,
    tool_router: Any = None,
    run_turn_fn: Optional[Callable[..., bool]] = None,
    synthesize_fn: Optional[Callable[..., bytes]] = None,
    deliver_audio_fn: Optional[Callable[..., Any]] = None,
    play_greeting_fn: Optional[Callable[..., bool]] = None,
    play_chime_fn: Optional[Callable[[], None]] = None,
    greeting_delay_s: float = 0.25,
) -> int:
    """Drop-in S1 continuous session runner used when BUJJI_S1_STREAMING=true."""
    partial_adapter = None
    vosk_dir = resolve_vosk_model_path()
    # Keep Vosk partials OFF by default until wired into SilenceBasedRecorder (avoids idle RAM/CPU contention)
    if _env_bool("BUJJI_S1_PARTIALS", False) and vosk_dir is not None:
        try:
            partial_adapter = VoskPartialAdapter(str(vosk_dir), sample_rate=16000)
            logger.info("S1 Vosk EN partials loaded from %s", vosk_dir)
        except Exception as exc:
            logger.info("S1 Vosk partials unavailable (%s); continuing without partials.", exc)

    keyword_checker = None
    if _env_bool("BUJJI_BARGE_REQUIRE_KEYWORD", True) and vosk_dir is not None:
        keyword_checker = load_vosk_keyword_checker(vosk_dir)

    active_en_engine = os.environ.get("BUJJI_TTS_EN", "edge").strip().lower() or "edge"
    if os.environ.get("BUJJI_MOTHER_VOICE_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}:
        active_en_engine = f"mother+{os.environ.get('BUJJI_ENGLISH_TTS_FALLBACK', 'edge_tts')}"

    warmup_ollama_async()

    runtime = RealtimeVoiceRuntime(
        llm=llm,
        synthesize_fn=(
            (lambda txt, lg: synthesize_fn(tts_manager, text=txt, language=lg, speaker=speaker, wake_mode=True))
            if synthesize_fn is not None
            else (lambda txt, lg: tts_manager.generate_speech(text=txt, language=lg, speaker_profile=speaker))
        ),
        orb=orb,
        tool_router=tool_router,
        partial_adapter=partial_adapter,
        silence_timeout_s=float(os.environ.get("CONTINUOUS_SILENCE_TIMEOUT_S", "60")),
        cache_engine_name=active_en_engine,
        keyword_checker=keyword_checker,
    )
    tm = runtime.turn_manager
    # Wire always-on VoskWakeEngine directly to pause Bujji mid-speech or mid-task on 'Bujji'
    def _on_wake_interrupt(matched_word: str, conf: float = 1.0, peak_amp: int = 0) -> None:
        runtime.pause_for_wake(matched_word, conf, peak_amp)

    if detector is not None and hasattr(detector, "set_on_trigger"):
        try:
            detector.set_on_trigger(_on_wake_interrupt)
        except Exception as exc:
            logger.debug("Could not attach wake interrupt callback: %s", exc)
    # NOTE: Do NOT start runtime.aec here — loopback starts ONLY when SPEAKING begins (saves CPU & stops discontinuities).

    start_state = TurnState.SPEAKING if greeting_bytes is not None else TurnState.LISTENING
    token = tm.open_session(reason="s1_wake_word", start_state=start_state)
    turn = turn_start
    in_wake_session.set()
    try:
        if greeting_bytes is not None and play_greeting_fn is not None and deliver_audio_fn is not None:
            try:
                played = play_greeting_fn(
                    wav_bytes=greeting_bytes,
                    play_fn=lambda b: deliver_audio_fn(b, orb=orb, use_echo_suppressor=False),
                )
                if not played and play_chime_fn is not None:
                    play_chime_fn()
                time.sleep(greeting_delay_s)
            except Exception as exc:
                logger.warning("S1 greeting failed; continuing to LISTENING: %s", exc)
            finally:
                if tm.session_active and tm.state != TurnState.LISTENING:
                    tm.transition(TurnState.LISTENING, reason="greeting_done")

        while tm.session_active:
            if tm.check_timeout():
                print("  [Bujji] Silence timeout — returning to standby.")
                break
            _int_kw = runtime.consume_interrupt_keyword()
            if _int_kw == "bujji" and deliver_audio_fn is not None:
                try:
                    _ack_txt = get_operator_ack_phrase()
                    _ack_wav = (
                        synthesize_fn(tts_manager, text=_ack_txt, language="en", speaker=speaker, wake_mode=True)
                        if synthesize_fn is not None
                        else tts_manager.generate_speech(text=_ack_txt, language="en", speaker_profile=speaker)
                    )
                    if _ack_wav:
                        deliver_audio_fn(_ack_wav, orb=orb, use_echo_suppressor=False)
                        runtime.record_spoken_reply(_ack_txt)
                except Exception:
                    pass
            runtime.wait_post_tts_cooldown()
            runtime.begin_partial_turn()
            audio = recorder.record()
            if audio is None:
                if tm.check_timeout():
                    break
                continue
            endpoint_ms = getattr(recorder, "last_endpoint_ms", None)
            endpoint_mono = getattr(recorder, "last_finalized_monotonic", None) or time.perf_counter()
            if endpoint_ms is not None:
                tm.record_stage_latency("endpoint_ms", endpoint_ms)
            tm.touch_activity()
            tm.transition(TurnState.THINKING, reason="utterance_captured")
            turn += 1
            try:
                ok = (
                    run_turn_fn(
                        audio=audio,
                        stt=stt,
                        llm=llm,
                        tts_manager=tts_manager,
                        speaker=speaker,
                        turn=turn,
                        debug_timing=debug_timing,
                        session=session,
                        summariser=summariser,
                        ltm=ltm,
                        orb=orb,
                        wake_mode=True,
                        turn_manager=tm,
                        tts_streamer=runtime.tts_streamer,
                        endpoint_monotonic=endpoint_mono,
                        cancel_event=token.cancel_event,
                        s1_runtime=runtime,
                    )
                    if run_turn_fn is not None
                    else False
                )
                tm.record_stage_latency("total_turn_ms", (time.perf_counter() - endpoint_mono) * 1000.0)
                if not token.is_cancelled:
                    tm.finish_turn(outcome="completed" if ok else "failed")
            except Exception as exc:
                logger.exception("S1 turn %d failed: %s", turn, exc)
                if not token.is_cancelled:
                    tm.finish_turn(outcome="crashed")
            if tm.session_active:
                if token.is_cancelled and tm.active_token is not None:
                    token = tm.active_token
                else:
                    token = tm.start_new_turn(reason="next_turn")
        return turn
    finally:
        if detector is not None and hasattr(detector, "set_on_trigger"):
            try:
                detector.set_on_trigger(None)
            except Exception:
                pass
        runtime.shutdown()
        in_wake_session.clear()
