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
from llm.hedged_stream import HedgedLLMStreamer, get_hedge_ms, warmup_ollama_async
from stt.aec import WASAPILoopbackAEC
from stt.streaming import LiveBargeInMonitor, VoskPartialAdapter
from tts.reply_cache import ReplyAudioCache
from tts.streamer import StreamingTTSPlayer, play_wav_bytes_interruptible
from voice.contracts import TurnState
from voice.metrics_store import TurnMetricsStore
from voice.turn_manager import TurnManager

logger = logging.getLogger("bujji.voice.runtime")

_DEFAULT_VOSK_REL = Path("models") / "vosk-model-small-en-in"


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
        barge_in_rms_db: float = -30.0,
        barge_in_min_frames: int = 3,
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
            if self.turn_manager.state in (TurnState.SPEAKING, TurnState.THINKING, TurnState.ACTING):
                self.turn_manager.handle_barge_in(reason="aec_user_speech")

        self.barge_in_monitor = LiveBargeInMonitor(
            on_barge_in=_barge_in_cb,
            rms_threshold_db=barge_in_rms_db,
            min_consecutive_frames=barge_in_min_frames,
            stream_factory=stream_factory,
        )

        self.event_bus.subscribe("system.kill", self._handle_kill_event)

    def _handle_kill_event(self, _ev: Any) -> None:
        self._killed.set()
        if self.tts_streamer is not None:
            self.tts_streamer.stop()
        self.barge_in_monitor.stop()
        self.aec.stop()

    def kill(self, reason: str = "operator_kill") -> None:
        """Broadcast immediate stop across bus, TTS, barge-in monitor, and AEC."""
        self.event_bus.publish("system.kill", SystemKillEvent(reason=reason))
        if self.turn_manager.session_active:
            self.turn_manager.close_session(reason=reason)

    def begin_partial_turn(self) -> None:
        """Reset partial tracking timers before capturing a new utterance."""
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
            text=text,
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
                system_prompt=system_prompt,
                cancel_event=active_cancel,
                on_first_token=_on_ft,
            ):
                if active_cancel.is_set():
                    break
                collected.append(tok)
                yield tok

        self.barge_in_monitor.start()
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
            self.barge_in_monitor.stop()

        return "".join(collected).strip(), streamer.last_winner, streamer.last_first_token_ms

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
    if vosk_dir is not None:
        try:
            partial_adapter = VoskPartialAdapter(str(vosk_dir), sample_rate=16000)
            logger.info("S1 Vosk EN partials loaded from %s", vosk_dir)
        except Exception as exc:
            logger.info("S1 Vosk partials unavailable (%s); continuing without partials.", exc)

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
        barge_in_rms_db=float(os.environ.get("BARGE_IN_RMS_DB", "-30.0")),
        barge_in_min_frames=int(os.environ.get("BARGE_IN_MIN_FRAMES", "3")),
    )
    tm = runtime.turn_manager
    runtime.aec.start()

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
        runtime.shutdown()
        in_wake_session.clear()
