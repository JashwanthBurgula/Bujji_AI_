"""
voice_loop.py -- Phase 3 (memory-optimised): Always-listening voice assistant.
Memory budget for 16 GB RAM:
  Component           When loaded       Est. RAM
  ──────────────────────────────────────────────
  Whisper small       startup           ~500 MB   ← reduced from medium (1.5 GB)
  Ollama qwen2.5:7b   first LLM call    ~4.5 GB   (separate Ollama process)
  Ollama KV-cache     per inference     ~64 MB    ← num_ctx=2048 (was ~1 GB at 32768)
  XTTS-v2             first TTS call    ~3.5 GB   (lazy, not at startup)
  OS + Python         always            ~2 GB
  ─────────────────────────────────────────────
  Peak (all warm)                       ~10.5 GB  ← comfortable on 16 GB
Key design decisions vs original voice_loop:
  1. Whisper small (not medium)  — saves 1 GB, quality still excellent for speech
  2. num_ctx=2048 for Ollama     — saves ~950 MB KV-cache vs default 32768
  3. num_thread=4 for Ollama     — avoids CPU/memory contention with Whisper
  4. gc.collect() after STT      — releases Whisper's per-turn temp allocations
  5. torch.set_num_threads(2)    — reduces torch overhead during Whisper inference
  6. XTTS already lazy in adapter— model loads on first generate_speech() call
  7. --model flag lets user drop  to qwen2.5:3b if still tight (documented below)
If you still run out of memory after this fix, run with:
    python run.py --model qwen2.5:3b
  qwen2.5:3b uses only ~2 GB vs 4.5 GB for 7b. Quality is still good for
  conversational voice use. Pull it first: ollama pull qwen2.5:3b
RULE: TTS calls MUST go through TTSManager.generate_speech() only.
      Never import from TTS.api outside tts/adapters/xtts_adapter.py.
"""
from __future__ import annotations
# env_setup MUST be the first import
import sys
import pathlib
import re
_here = pathlib.Path(__file__).resolve().parent
if str(_here) in sys.path:
    sys.path.remove(str(_here))
sys.path.insert(0, str(_here))
if "voice" in sys.modules and not hasattr(sys.modules["voice"], "confirmation"):
    del sys.modules["voice"]
import env_setup  # noqa: F401
from paths import MEMORY_DB, startup_banner_lines
import gc
import io
import logging
import os
import threading
import time
import asyncio
from pathlib import Path
from typing import Optional
import numpy as np
import sounddevice as sd
import soundfile as sf
# Reduce torch thread count before loading any torch-based model.
# This caps per-operation memory overhead and avoids contention with
# the sounddevice audio thread and the Ollama subprocess.
try:
    import torch
    torch.set_num_threads(2)
    torch.set_num_interop_threads(2)
except (ImportError, RuntimeError):
    pass  # torch not installed or threads already initialized
from stt import (
    WhisperSTT, TranscriptionResult,
    PushToTalkRecorder, SilenceBasedRecorder,
    WakeWordDetector, TriggerMode,
    play_activation_chime, play_done_chime, play_error_chime,
    echo_suppressor,
)
from voice.confirmation import voice_confirmation_manager, VoiceConfirmationManager
from stt.whisper_stt  import ALLOWED_LANGUAGES, LANGUAGE_FALLBACK
from tts.engine       import SpeakerProfile
from tts.manager      import TTSManager
from tts.adapters.xtts_adapter    import XTTSEngine
from tts.adapters.edge_tts_adapter import EdgeTTSEngine
from tts.hybrid_turn_manager import hybrid_turn_manager, HybridTurnManager
from llm.factory      import create_llm
from llm.base         import LLMProvider
from tools            import tool_router
from tools.registry   import Tool
from memory.session   import SessionMemory
from memory.summariser import ContextSummariser
from memory.long_term  import LongTermMemory        # NEW: SQLite long-term memory
from memory.reminders  import ReminderStore, ReminderScheduler   # Phase 6B
from database.session  import AsyncSessionLocal     # shim: returns NullSession (safe no-op)
from memory.service    import MemoryService         # shim: delegates to LongTermMemory
from uuid import uuid4
# ── Logging ────────────────────────────────────────────────────────────────
from core.logger import TaskIDFilter
from security.redaction import PIIRedactionFilter

_log_handlers = [
    logging.StreamHandler(sys.stdout),
    logging.FileHandler(str(env_setup.LOGS_DIR / "bujji.log"), encoding="utf-8"),
]
_task_id_filter = TaskIDFilter()
_pii_filter = PIIRedactionFilter()
for _h in _log_handlers:
    _h.addFilter(_task_id_filter)
    _h.addFilter(_pii_filter)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [task_id=%(task_id)s] %(name)s: %(message)s",
    handlers=_log_handlers,
)
logger = logging.getLogger("voice_loop")
# ── Banners ─────────────────────────────────────────────────────────────────
_BANNER_P3 = """
╔══════════════════════════════════════════════════════╗
║          B U J J I  —  Personal AI Assistant         ║
║       Phase 3 · Always-Listening (Mem-Optimised)     ║
╚══════════════════════════════════════════════════════╝
"""
_BANNER_P2 = """
╔══════════════════════════════════════════════════════╗
║          B U J J I  —  Personal AI Assistant         ║
║          Phase 2 · Push-to-Talk Mode                 ║
╚══════════════════════════════════════════════════════╝
"""
# ── Memory helpers ─────────────────────────────────────────────────────────
def _ram_mb() -> float:
    """Current process RSS in MB (for logging/diagnostics)."""
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return 0.0
def _gc_and_log(label: str):
    """Force GC and log memory usage. Releases temp buffers between stages."""
    gc.collect()
    mb = _ram_mb()
    if mb > 0:
        logger.debug("RAM after %s: %.0f MB", label, mb)
# ── TTS helpers ────────────────────────────────────────────────────────────
def build_tts_manager(voice_sample_path: Optional[str] = None) -> tuple[TTSManager, SpeakerProfile]:
    sample = Path(voice_sample_path) if voice_sample_path else None
    if sample is not None and sample.exists():
        clips = [sample]
    else:
        default_sample = env_setup.VOICE_SAMPLES / "reference.wav"
        if not default_sample.exists():
            raise FileNotFoundError(
                f"Voice sample not found.\n"
                f"  Expected : {default_sample}\n"
                f"  Or set   : BUJJI_VOICE_SAMPLE in .env\n"
                f"  Diagnose : python run.py --diagnose-voice your_recording.wav"
            )
        # Check if companion multi-clip samples exist for rich voice cloning
        eng_conv = env_setup.VOICE_SAMPLES / "mother_english_conversational.wav"
        te_adv = env_setup.VOICE_SAMPLES / "mother_telugu_advice.wav"
        clips = []
        if eng_conv.exists():
            clips.append(eng_conv)
        if te_adv.exists():
            clips.append(te_adv)
        if not clips or default_sample not in clips:
            clips.append(default_sample)
    speaker = SpeakerProfile(name="default", reference_clips=clips)
    # ── English TTS: XTTS-v2 (voice cloning from reference.wav) ─────────────
    # Lazy-load: weights (~2 GB) load on first generate_speech() call.
    xtts = XTTSEngine(gpu=False)
    # ── Telugu TTS: Microsoft Edge Neural TTS (te-IN-MohanNeural) ───────────
    # High-quality Microsoft neural voice. Speaks proper Telugu — no Hindi
    # phonetics hack. Requires internet on first synthesis per sentence.
    # Change BUJJI_TE_VOICE in .env to switch voice:
    #   te-IN-MohanNeural   (male,   default)
    #   te-IN-ShrutiNeural  (female, warm)
    edge = EdgeTTSEngine()
    # Mother Voice default configuration
    import os as _os
    tts_en = _os.environ.get("BUJJI_TTS_EN", "edge").strip().lower()
    if tts_en not in ("edge", "xtts"):
        tts_en = "edge"
    mother_enabled = _os.environ.get(
        "BUJJI_MOTHER_VOICE_ENABLED", "0"
    ).strip().lower() in {"1", "true", "yes", "on"}
    engines = {
        "xtts": xtts,
        "edge_tts": edge,
    }
    routing = {
        "en": "xtts" if tts_en == "xtts" else "edge_tts",
        "te": "edge_tts",
    }
    fallback_routing = {"en": "edge_tts"} if tts_en == "xtts" else {}
    # Preload XTTS in background only when explicitly opted in via BUJJI_TTS_EN=xtts
    # so the first spoken turn never blocks for ~36s on model load.
    if tts_en == "xtts" and not mother_enabled:
        def _preload_xtts() -> None:
            try:
                xtts._ensure_loaded()
            except Exception as exc:
                logger.warning("Background XTTS preload failed (will fall back to Edge TTS): %s", exc)

        import threading as _threading

        _threading.Thread(
            target=_preload_xtts,
            name="bujji-xtts-preload",
            daemon=True,
        ).start()
    logger.info("TTS EN engine selected: %s (BUJJI_TTS_EN=%s)", routing["en"], tts_en)
    if mother_enabled:
        from tts.adapters.mother_voice_adapter import MotherVoiceTTSEngine
        engines["mother_voice"] = MotherVoiceTTSEngine()
        routing = {
            "en": "mother_voice",
            "te": "mother_voice",
            "mixed": "mother_voice",
            "te-en": "mother_voice",
        }
        # In Mother Voice mode, allow fast EdgeTTS fallback for English dynamic text to avoid 108s CPU stalls
        english_fallback = os.environ.get("BUJJI_ENGLISH_TTS_FALLBACK", "edge_tts").strip().lower()
        if english_fallback not in engines:
            english_fallback = "edge_tts" if "edge_tts" in engines else "xtts"
        fallback_routing = {
            "en": english_fallback,
        }
        logger.info(
            "Local Mother Voice enabled; English fallback engine '%s' active for dynamic speech.",
            english_fallback,
        )
    manager = TTSManager(
        routing=routing,
        engines=engines,
        default_language="en",
        fallback_routing=fallback_routing,
    )
    return manager, speaker
def play_wav_bytes(wav_bytes: bytes, *, use_echo_suppressor: bool = True):
    def _play():
        try:
            buf      = io.BytesIO(wav_bytes)
            data, sr = sf.read(buf, dtype="float32")
            try:
                sd.play(data, samplerate=sr)
                sd.wait()
            except Exception as e_play:
                logger.warning(f"Audio playback error: {e_play}")
        except Exception as exc:
            logger.warning(f"Failed to decode or play WAV bytes: {exc}")

    if use_echo_suppressor:
        with echo_suppressor.suppress():
            _play()
    else:
        _play()
def _fmt(label: str, t: float) -> str:
    return f"  {label:<22} {t*1000:6.0f} ms"


def _has_usable_gpu() -> bool:
    """Return True only when a CUDA device is actually available for XTTS/Chatterbox."""
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _synthesize_speech_responsive(
    tts_manager: TTSManager,
    text: str,
    language: str,
    speaker: SpeakerProfile,
    *,
    wake_mode: bool = False,
) -> bytes:
    """
    Generate speech without letting CPU Mother Voice / Telugu TTS block live turns for ~45s.
    On CPU-only systems in wake mode, dynamic Telugu replies route to the fast fallback
    engine (e.g. edge_tts) while pre-rendered greeting/ack assets remain Mother Voice.
    Also recovers if an engine raises on non-English languages when a fallback engine exists.
    """
    fallback_routing = getattr(tts_manager, "fallback_routing", None)
    engines = getattr(tts_manager, "engines", None)
    allow_dyn_cpu = os.environ.get("BUJJI_MOTHER_VOICE_DYNAMIC_CPU", "").strip().lower() in {
        "1", "true", "yes", "on"
    }

    fallback_name = None
    if isinstance(fallback_routing, dict):
        fallback_name = fallback_routing.get(language) or fallback_routing.get("en")
    if isinstance(engines, dict):
        if not fallback_name or fallback_name not in engines:
            if "edge_tts" in engines:
                fallback_name = "edge_tts"
            elif "xtts" in engines:
                fallback_name = "xtts"
            else:
                fallback_name = None
    else:
        fallback_name = None

    def _engine_generate(eng, t_txt: str, t_lang: str, t_spk: SpeakerProfile) -> bytes:
        if hasattr(eng, "generate"):
            return eng.generate(text=t_txt, language=t_lang, speaker=t_spk)
        if hasattr(eng, "generate_speech"):
            return eng.generate_speech(text=t_txt, language=t_lang, speaker_profile=t_spk)
        raise AttributeError(f"Engine {eng} has neither generate nor generate_speech")

    tts_en_pref = os.environ.get("BUJJI_TTS_EN", "edge").strip().lower()
    if (
        language == "en"
        and tts_en_pref == "edge"
        and "edge_tts" in engines
    ):
        logger.debug("[TTS-Responsive] Direct edge_tts fast route for dynamic EN (BUJJI_TTS_EN=edge).")
        return _engine_generate(engines["edge_tts"], text, language, speaker)

    if (
        wake_mode
        and language == "te"
        and fallback_name is not None
        and not allow_dyn_cpu
        and not _has_usable_gpu()
    ):
        logger.info(
            "[TTS-Responsive] Wake CPU mode: routing dynamic '%s' reply via fast '%s' engine.",
            language, fallback_name,
        )
        return _engine_generate(engines[fallback_name], text, language, speaker)

    try:
        return tts_manager.generate_speech(
            text=text,
            language=language,
            speaker_profile=speaker,
        )
    except Exception as exc:
        if language != "en" and fallback_name is not None:
            logger.warning(
                "[TTS-Responsive] Primary TTS for lang='%s' failed (%s); falling back to '%s'.",
                language, exc, fallback_name,
            )
            return _engine_generate(engines[fallback_name], text, language, speaker)
        raise


def _deliver_audio(
    wav_bytes: bytes,
    mother_enabled: bool = False,
    use_hybrid: bool = False,
    orb=None,
    use_echo_suppressor: bool = True,
) -> None:
    """Transition orb to 'speaking' right before playback and play audio cleanly."""
    if orb is not None:
        orb.send("speaking", 0.45)
    if use_hybrid and mother_enabled:
        hybrid_turn_manager.deliver_final_response(wav_bytes)
    elif use_echo_suppressor:
        play_wav_bytes(wav_bytes)
    else:
        try:
            play_wav_bytes(wav_bytes, use_echo_suppressor=False)
        except TypeError:
            play_wav_bytes(wav_bytes)


# ── One conversation turn ───────────────────────────────────────────────────
_PENDING_ECHO_CONFIRM: Optional[tuple[str, float]] = None
_PENDING_ECHO_TTL_S = 30.0
_ECHO_AFFIRMATIVE_RE = re.compile(
    r"^(?:(?:yes|yeah|yep|yup|ok|okay|sure|confirm|do\s+it|go\s+ahead|proceed)(?:[,.\s]+(?:bujji|please|do\s+it|go\s+ahead|send\s+it))*)\s*[.!]*$",
    re.IGNORECASE,
)
_ECHO_NEGATIVE_RE = re.compile(
    r"^(?:(?:no|nope|cancel|stop|never\s+mind|nevermind|abort)(?:[,.\s]+(?:bujji|please))*)\s*[.!]*$",
    re.IGNORECASE,
)


def _store_pending_echo(command_text: str) -> None:
    global _PENDING_ECHO_CONFIRM
    _PENDING_ECHO_CONFIRM = (command_text.strip(), time.monotonic())


def _has_pending_echo() -> bool:
    global _PENDING_ECHO_CONFIRM
    if _PENDING_ECHO_CONFIRM is None:
        return False
    _cmd, ts = _PENDING_ECHO_CONFIRM
    if (time.monotonic() - ts) > _PENDING_ECHO_TTL_S:
        _PENDING_ECHO_CONFIRM = None
        return False
    return True


def _consume_pending_echo() -> Optional[str]:
    global _PENDING_ECHO_CONFIRM
    if not _has_pending_echo():
        return None
    cmd, _ts = _PENDING_ECHO_CONFIRM  # type: ignore[misc]
    _PENDING_ECHO_CONFIRM = None
    return cmd


def _get_min_stt_confidence() -> float:
    raw = os.environ.get("BUJJI_STT_MIN_CONFIDENCE", "0.55").strip()
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return 0.55


def _deliver_reply(
    reply: str,
    *,
    lang: str,
    tts_manager: TTSManager,
    speaker: SpeakerProfile,
    wake_mode: bool,
    mother_enabled: bool = False,
    use_hybrid: bool = False,
    orb=None,
    timings: Optional[dict[str, float]] = None,
    turn_manager=None,
    tts_streamer=None,
    endpoint_monotonic: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
    s1_runtime=None,
) -> None:
    """Synthesize and play a reply, streaming sentence-by-sentence when tts_streamer is active."""
    t_tts = time.perf_counter()
    if tts_streamer is not None and turn_manager is not None:
        from stt.streaming import LiveBargeInMonitor
        from voice.contracts import TurnState
        from voice.runtime import BargeInGate

        barge_fired = threading.Event()
        shared_aec = getattr(s1_runtime, "aec", None) if s1_runtime is not None else None
        shared_kw = (
            getattr(getattr(s1_runtime, "barge_in_gate", None), "_keyword_checker", None)
            if s1_runtime is not None
            else None
        )
        barge_gate = BargeInGate(
            turn_manager=turn_manager,
            aec=shared_aec,
            keyword_checker=shared_kw,
        )

        def _on_barge(detected_mono: float) -> None:
            if barge_fired.is_set() or turn_manager.state not in (TurnState.SPEAKING, TurnState.ACTING):
                return
            barge_fired.set()
            if cancel_event is not None:
                cancel_event.set()
            kw = getattr(barge_gate, "last_keyword", None) or "stop"
            if s1_runtime is not None and hasattr(s1_runtime, "save_paused_context") and reply:
                s1_runtime.save_paused_context(reply_text=reply)
            ev = turn_manager.handle_barge_in(reason=f"keyword_{kw}", language=lang)
            logger.info(
                "live_barge_in task_id=%s stop_ms=%.2f prev_state=%s keyword=%s",
                ev.task_id,
                ev.stop_latency_ms or 0.0,
                ev.from_state.value,
                kw,
            )
            if kw == "bujji" and s1_runtime is not None:
                from voice.runtime import get_operator_ack_phrase

                try:
                    ack_txt = get_operator_ack_phrase()
                    ack_wav = _synthesize_speech_responsive(
                        tts_manager, text=ack_txt, language="en", speaker=speaker, wake_mode=True
                    )
                    if ack_wav:
                        _deliver_audio(ack_wav, orb=orb, use_echo_suppressor=False)
                except Exception:
                    pass

        # Wait until TTS actually starts playing before marking first_audio / arming barge-in
        orig_on_fa = getattr(tts_streamer, "_on_first_audio", None)

        def _wrapped_on_fa(tid: int, ms: float) -> None:
            if turn_manager.state != TurnState.SPEAKING and turn_manager.session_active:
                try:
                    turn_manager.transition(TurnState.SPEAKING, reason="tts_streaming")
                except Exception:
                    pass
            barge_gate.mark_first_audio()
            if shared_aec is not None:
                shared_aec.start()
            if callable(orig_on_fa):
                orig_on_fa(tid, ms)

        monitor = LiveBargeInMonitor(
            on_barge_in=_on_barge,
            rms_threshold_db=barge_gate.rms_threshold_db,
            min_consecutive_frames=barge_gate.min_consecutive_frames,
            frame_processor=(shared_aec.process_mic_frame if shared_aec is not None else None),
            on_frame=barge_gate.evaluate_frame,
        )
        tts_streamer._on_first_audio = _wrapped_on_fa
        try:
            with monitor:
                completed, first_audio_ms = tts_streamer.speak_reply_streaming(
                    reply,
                    turn_id=turn_manager.active_turn_id,
                    task_id=turn_manager.active_task_id,
                    language=lang,
                    endpoint_monotonic=endpoint_monotonic,
                    cancel_event=cancel_event,
                )
        finally:
            tts_streamer._on_first_audio = orig_on_fa
            if shared_aec is not None:
                shared_aec.stop()
            barge_gate.reset_turn()
        if first_audio_ms is not None and not barge_fired.is_set():
            turn_manager.record_stage_latency("first_audio_ms", first_audio_ms)
        if timings is not None:
            timings["tts+play"] = time.perf_counter() - t_tts
            if first_audio_ms is not None:
                timings["first_audio"] = first_audio_ms / 1000.0
        if not completed and not barge_fired.is_set():
            logger.debug("Streaming reply did not complete cleanly.")
        return

    wav_bytes = _synthesize_speech_responsive(
        tts_manager,
        text=reply,
        language=lang,
        speaker=speaker,
        wake_mode=wake_mode,
    )
    if timings is not None:
        timings["tts"] = time.perf_counter() - t_tts
    t_play = time.perf_counter()
    if turn_manager is not None and endpoint_monotonic is not None:
        first_audio_ms = round(max(0.0, (t_play - endpoint_monotonic) * 1000.0), 3)
        turn_manager.record_stage_latency("first_audio_ms", first_audio_ms)
    _deliver_audio(
        wav_bytes,
        mother_enabled=mother_enabled,
        use_hybrid=use_hybrid,
        orb=orb,
        use_echo_suppressor=not wake_mode,
    )
    if timings is not None:
        timings["play"] = time.perf_counter() - t_play


def _run_turn(
    audio: np.ndarray,
    stt: WhisperSTT,
    llm: LLMProvider,
    tts_manager: TTSManager,
    speaker: SpeakerProfile,
    turn: int,
    debug_timing: bool,
    session: Optional[SessionMemory] = None,
    summariser: Optional[ContextSummariser] = None,
    ltm=None,
    confirmation_manager: Optional[VoiceConfirmationManager] = None,
    orb=None,
    wake_mode: bool = False,
    turn_manager=None,
    tts_streamer=None,
    endpoint_monotonic: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
    s1_runtime=None,
) -> bool:
    # STT
    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    result: TranscriptionResult = stt.transcribe_numpy(audio, sample_rate=16000)
    timings['stt'] = time.perf_counter() - t0
    if turn_manager is not None:
        turn_manager.record_stage_latency("stt_final_ms", timings['stt'] * 1000.0)
    _gc_and_log('stt')
    if not result.accepted:
        reason = result.rejection_reason
        if 'vad_no_speech' in reason:
            print('  [Bujji] I did not hear anything. Try again.\n')
        elif any(x in reason for x in ('hallucination', 'repetition', 'empty')):
            print("  [Bujji] I couldn't understand that clearly. Could you repeat?\n")
        else:
            print(f'  [Bujji] (poor audio quality: {reason})\n')
        play_error_chime()
        logger.info('Turn %d: STT rejected -- %s (conf=%.2f)', turn, reason, result.confidence)
        return False
    text = result.text
    try:
        from brain.wake_normalizer import canonicalize_asr_text, is_wake_only_utterance
        text = canonicalize_asr_text(text)
    except Exception:
        def is_wake_only_utterance(_t: str) -> bool:
            return False
    lang = result.language
    print(f'  [You ({lang.upper()})] {text}')
    logger.info('Turn %d: STT OK lang=%s conf=%.2f text=%r', turn, lang, result.confidence, text[:60])

    # S1.3 Resume paused reply/task when user says "continue" / "resume"
    if s1_runtime is not None and hasattr(s1_runtime, "has_paused_context") and s1_runtime.has_paused_context():
        from voice.runtime import is_resume_command

        if is_resume_command(text):
            paused_reply, paused_task = s1_runtime.pop_paused_context()
            resume_text = paused_reply or (f"Resuming {paused_task}." if paused_task else "Continuing where we left off.")
            print(f'\n  [Bujji ({lang.upper()})] {resume_text}\n')
            _deliver_reply(
                resume_text,
                lang=lang,
                tts_manager=tts_manager,
                speaker=speaker,
                wake_mode=wake_mode,
                orb=orb,
                timings=timings,
                turn_manager=turn_manager,
                tts_streamer=tts_streamer,
                endpoint_monotonic=endpoint_monotonic,
                cancel_event=cancel_event,
                s1_runtime=s1_runtime,
            )
            return True

    # S1.2 echo-tail rejection: drop low-conf captures matching Bujji's last spoken reply
    if s1_runtime is not None and hasattr(s1_runtime, "is_echo_tail"):
        try:
            _is_echo, _ov = s1_runtime.is_echo_tail(text, result.confidence)
            if _is_echo:
                logger.info("Turn %d: Dropped speaker echo tail (overlap=%.2f, conf=%.2f)", turn, _ov, result.confidence)
                return True
        except Exception:
            pass

    # Push final transcript to Orb live pill (if running)
    if orb is not None and hasattr(orb, "send_transcript"):
        try:
            tid = turn_manager.active_turn_id if turn_manager is not None else turn
            orb.send_transcript(text, is_final=True, turn_id=tid)
        except Exception:
            pass

    # Check pending ECHO_CONFIRM command BEFORE gating so 'Yes' / 'Yes, Bujji' / 'Do it'
    # immediately executes the exact confirmed utterance instead of hitting chat LLM.
    _echo_confirmed_bypass = False
    if _has_pending_echo() and result.confidence >= 0.40:
        if _ECHO_AFFIRMATIVE_RE.match(text.strip()):
            _confirmed_cmd = _consume_pending_echo()
            if _confirmed_cmd:
                logger.info("Turn %d: ECHO_CONFIRM AFFIRMATIVE -> executing %r", turn, _confirmed_cmd)
                text = _confirmed_cmd
                _echo_confirmed_bypass = True
        elif _ECHO_NEGATIVE_RE.match(text.strip()):
            _consume_pending_echo()
            reply = "Cancelled." if lang != "te" else "Raddhu cheyabadindi."
            print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
            _deliver_reply(
                reply,
                lang=lang,
                tts_manager=tts_manager,
                speaker=speaker,
                wake_mode=wake_mode,
                orb=orb,
                timings=timings,
                turn_manager=turn_manager,
                tts_streamer=tts_streamer,
                endpoint_monotonic=endpoint_monotonic,
                cancel_event=cancel_event,
                s1_runtime=s1_runtime,
            )
            return True

    # ── P1.6 Three-Tier Confidence Gate ───────────────────────────────────
    # >= 0.75: ACT | 0.55..0.75: ECHO_CONFIRM (actions) / ANSWER (chat) | < 0.55: ASK_REPEAT
    from stt.confidence import ConfidenceTier, evaluate_confidence

    _lower_t = text.strip().lower()
    _looks_like_action = any(
        _lower_t.startswith(v)
        for v in (
            "open ", "close ", "launch ", "start ", "call ", "message ",
            "send ", "delete ", "set ", "mute", "unmute", "volume ",
            "brightness ", "lock ", "shutdown", "restart",
        )
    ) or any(w in _lower_t for w in ("cheyyi", "pampu", "penchu", "thagginchu", "aapeyi"))
    cm = confirmation_manager or voice_confirmation_manager
    _has_pending_confirm = False
    try:
        _has_pending_confirm = bool(
            cm.is_enabled() and cm.has_pending() and not cm.is_timed_out()
        )
    except Exception:
        _has_pending_confirm = False

    task_id = turn_manager.active_task_id if turn_manager is not None else f"turn-{turn}"
    decision = evaluate_confidence(
        result.confidence,
        text,
        language=lang,
        is_action=_looks_like_action,
        task_id=task_id,
        has_pending_confirmation=_has_pending_confirm,
    )
    if (not _echo_confirmed_bypass) and decision.tier in (ConfidenceTier.ASK_REPEAT, ConfidenceTier.ECHO_CONFIRM):
        if decision.tier == ConfidenceTier.ECHO_CONFIRM:
            _store_pending_echo(text)
        reply = decision.spoken_prompt or (
            "Sarigga vinapadaledu. Malli cheppandi."
            if lang == "te"
            else "I didn't catch that clearly. Could you please repeat?"
        )
        print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
        if turn_manager is not None:
            turn_manager.record_stage_latency("route_ms", 0.0)
            turn_manager.record_stage_latency("llm_first_token_ms", 0.0)
        _deliver_reply(
            reply,
            lang=lang,
            tts_manager=tts_manager,
            speaker=speaker,
            wake_mode=wake_mode,
            orb=orb,
            timings=timings,
            turn_manager=turn_manager,
            tts_streamer=tts_streamer,
            endpoint_monotonic=endpoint_monotonic,
            cancel_event=cancel_event,
            s1_runtime=s1_runtime,
        )
        return True

    # In active wake sessions, bare "Bujji" / "Hey Bujji" just re-confirms readiness
    # immediately instead of invoking a slow LLM greeting or closing the turn.
    if wake_mode and is_wake_only_utterance(text):
        ack_wav = load_greeting_bytes() or hybrid_turn_manager._phrase_bank.get_acknowledgement(
            language=lang, is_working=False
        )
        if ack_wav:
            _deliver_audio(ack_wav, orb=orb, use_echo_suppressor=False)
        else:
            play_activation_chime()
        return True

    mother_enabled = os.environ.get(
        "BUJJI_MOTHER_VOICE_ENABLED", "1"
    ).strip().lower() in {"1", "true", "yes", "on"}
    # ── Instant Mother Voice Contextual Response (e.g. Greetings & Well-being) ──
    # Always active when phrase bank is available so the user always hears their mother's voice
    contextual = hybrid_turn_manager.get_contextual_response(text, language=lang)
    if contextual is not None:
        reply_text, wav_bytes = contextual
        disp_lang = "te" if any("\u0C00" <= ch <= "\u0C7F" for ch in reply_text) else lang
        print(f'\n  [Bujji ({disp_lang.upper()})] {reply_text}\n')
        if session is not None:
            session.add_turn(user_text=text, assistant_text=reply_text, language=lang, tool_name="greeting")
        if ltm is not None:
            try:
                ltm.save_turn(user_text=text, assistant_text=reply_text, language=lang, tool_name="greeting")
            except Exception:
                pass
        t0 = time.time()
        _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
        timings['play'] = time.time() - t0
        if debug_timing:
            print(f"  ── Turn {turn} timing (Instant Mother Voice) ──")
            print(_fmt("stt", timings.get("stt", 0.0)))
            print(_fmt("play", timings['play']))
            print(_fmt("TOTAL", timings.get("stt", 0.0) + timings['play']))
            print()
        return True
    # Check for ambiguous fuzzy command resolution (e.g. uncertain contact/app)
    if getattr(result, "is_ambiguous", False) and result.confirmation_question:
        reply = result.confirmation_question
        print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
        if session is not None:
            session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name="resolver")
        t0 = time.time()
        wav_bytes = _synthesize_speech_responsive(
            tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
        )
        timings['tts'] = time.time() - t0
        _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
        return True
    # ── Phase 4A: Voice Confirmation Lifecycle ────────────────────────────────
    cm = confirmation_manager or voice_confirmation_manager
    if cm.is_enabled():
        # Case A: Check if pending confirmation timed out
        if cm.is_timed_out():
            logger.info("Turn %d: Voice confirmation TIMED OUT", turn)
            cm.clear()
            reply = "Confirmation timed out." if lang != "te" else "Confirmation samayam mugisindi."
            print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
            if session is not None:
                session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name="confirmation_timeout")
            t0 = time.time()
            wav_bytes = _synthesize_speech_responsive(
                tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
            )
            timings['tts'] = time.time() - t0
            _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
            return True
        # Case B: Check if a confirmation is currently pending
        if cm.has_pending():
            pending = cm.get_pending()
            if pending is not None:
                # 1. Affirmative answer -> Confirm and execute action
                if cm.is_affirmative(text, language=lang):
                    logger.info("Turn %d: Voice confirmation AFFIRMATIVE for action=%r", turn, pending.action)
                    action_name = pending.action
                    task_override = pending.task
                    cm.confirm()
                    # Execute confirmed action via ExecutiveBrain
                    from brain.executive_brain import executive_brain
                    reply, exec_task = executive_brain.process_utterance(
                        text=action_name,
                        language=lang,
                        confirmed=True,
                        task_override=task_override,
                    )
                    print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
                    if session is not None:
                        session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name=action_name)
                    t0 = time.time()
                    wav_bytes = _synthesize_speech_responsive(
                        tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
                    )
                    timings['tts'] = time.time() - t0
                    _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
                    return True
                # 2. Negative answer -> Cancel pending action
                if cm.is_negative(text, language=lang):
                    logger.info("Turn %d: Voice confirmation CANCELLED for action=%r", turn, pending.action)
                    cm.cancel()
                    reply = "Action cancelled." if lang != "te" else "Action raddhu cheyabadindi."
                    print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
                    if session is not None:
                        session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name="confirmation_cancel")
                    t0 = time.time()
                    wav_bytes = _synthesize_speech_responsive(
                        tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
                    )
                    timings['tts'] = time.time() - t0
                    _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
                    return True
                # 3. Invalid confirmation response -> Cannot execute action; prompt user to clarify
                logger.info("Turn %d: Invalid voice confirmation response for action=%r: %r", turn, pending.action, text)
                reply = (
                    f"Please say yes to confirm executing {pending.action}, or cancel to abort."
                    if lang != "te"
                    else f"{pending.action} confirm cheyataniki avunu anali, lekapothe cancel cheyandi."
                )
                print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
                if session is not None:
                    session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name="confirmation_invalid")
                t0 = time.time()
                wav_bytes = _synthesize_speech_responsive(
                    tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
                )
                timings['tts'] = time.time() - t0
                _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
                return True
        # Case C: Check if current utterance initiates an action requiring confirmation
        from brain.intent_engine import intent_engine
        parsed_task = intent_engine.parse(text, language=lang)
        if parsed_task.requires_confirmation:
            question = parsed_task.confirmation_question or f"Are you sure you want to execute {parsed_task.action}?"
            cm.request_confirmation(
                action=parsed_task.action,
                parameters=parsed_task.parameters,
                question=question,
                task=parsed_task,
                language=lang,
            )
            reply = question
            print(f'\n  [Bujji ({lang.upper()})] {reply}\n')
            if session is not None:
                session.add_turn(user_text=text, assistant_text=reply, language=lang, tool_name="awaiting_confirmation")
            t0 = time.time()
            wav_bytes = _synthesize_speech_responsive(
                tts_manager, text=reply, language=lang, speaker=speaker, wake_mode=wake_mode,
            )
            timings['tts'] = time.time() - t0
            _deliver_audio(wav_bytes, orb=orb, use_echo_suppressor=not wake_mode)
            return True
    # Tool routing (supports compound "open X and tell/ask/what..." — action & LLM run in parallel!)
    t0 = time.time()
    tool_result: Optional[str] = None
    tool_name:   Optional[str] = None
    _compound_tail: Optional[str] = None
    _compound_llm_reply: Optional[str] = None
    _compound_llm_s: float = 0.0
    from voice.compound_splitter import split_compound_command

    _cmp = split_compound_command(text)
    if _cmp is not None:
        from concurrent.futures import ThreadPoolExecutor

        def _run_head():
            return tool_router.route(_cmp.action_text)

        def _run_tail():
            tl0 = time.perf_counter()
            tail_ans = llm.generate(
                user_message=_cmp.question_text,
                history=session.get_history() if session is not None else None,
                extra_context=session.get_overflow_summary() if session is not None else "",
                tool_result=None,
                tool_name=None,
                detected_language=lang,
            )
            return tail_ans, (time.perf_counter() - tl0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_head = pool.submit(_run_head)
            f_tail = pool.submit(_run_tail)
            _head_route = f_head.result()
            if _head_route:
                tool_name, tool_result = _head_route
                _compound_tail = _cmp.question_text
                print(f'  [Tool: {tool_name}] {tool_result}')
            _compound_llm_reply, _compound_llm_s = f_tail.result()
    if tool_result is None:
        _route_text = re.sub(r"\s+\b(?:and|then|please)\s*$", "", text.strip(), flags=re.IGNORECASE).strip()
        route = tool_router.route(_route_text or text)
        if route:
            tool_name, tool_result = route
            print(f'  [Tool: {tool_name}] {tool_result}')
    timings['tool'] = time.time() - t0
    if turn_manager is not None:
        turn_manager.record_stage_latency("route_ms", timings['tool'] * 1000.0)
    # Memory context
    t0 = time.time()
    history:       Optional[list] = None
    extra_context: str            = ''
    if tool_result is None:
        if session is not None:
            if session.needs_summarisation() and summariser is not None:
                raw_overflow = session.get_overflow_turns_text()
                overflow_n = session.overflow_count
                # Run summarisation off the spoken turn path so memory_ms never stalls replies.
                def _bg_summarise(raw_txt: str, sess_ref, sum_ref, count: int) -> None:
                    try:
                        summary_txt = sum_ref.summarise(raw_txt)
                        if summary_txt:
                            sess_ref.set_overflow_summary(summary_txt)
                            logger.info("Background summarised %d overflowed exchanges.", count)
                    except Exception as sum_err:
                        logger.warning("Background summarisation failed: %s", sum_err)

                import threading as _bg_threading

                _bg_threading.Thread(
                    target=_bg_summarise,
                    args=(raw_overflow, session, summariser, overflow_n),
                    name="bujji-ctx-summarise",
                    daemon=True,
                ).start()
            history       = session.get_history() or None
            extra_context = session.get_overflow_summary() or ''
        if ltm is not None:
            try:
                ltm_ctx = ltm.load_context(text)
                if ltm_ctx:
                    logger.debug('Turn %d: LTM injected %d chars', turn, len(ltm_ctx))
                    extra_context = (ltm_ctx + '\n\n' + extra_context).strip() if extra_context else ltm_ctx
            except Exception as e:
                logger.warning('Turn %d: LTM.load_context failed: %s', turn, e)
    timings['memory'] = time.time() - t0
    _s1_already_spoke = False
    if tool_result and _compound_tail and _compound_llm_reply is not None:
        timings['llm'] = _compound_llm_s
        reply = f"{tool_result} {_compound_llm_reply}".strip()
    elif tool_result:
        reply = tool_result
        timings['llm'] = 0.0
    else:
        from brain.smart_fallback import try_smart_action_fallback
        t0 = time.time()
        smart_route = try_smart_action_fallback(text, llm=llm, language=lang)
        if smart_route is not None:
            tool_name, reply = smart_route
            timings['llm'] = time.time() - t0
            print(f'  [SmartAction: {tool_name}] {reply}')
        else:
            # Ack filler disabled by default (BUJJI_ENABLE_ACK_FILLER=0) per owner preference
            ack_enabled = os.environ.get(
                "BUJJI_ENABLE_ACK_FILLER", "0"
            ).strip().lower() in {"1", "true", "yes", "on"}
            if (
                ack_enabled
                and mother_enabled
                and not hybrid_turn_manager.is_acknowledging()
                and hybrid_turn_manager.should_acknowledge(text, tool_name=None)
            ):
                try:
                    logger.info("Turn %d: Queuing early Mother Voice acknowledgement before LLM", turn)
                    hybrid_turn_manager.play_acknowledgement(language=lang, is_working=True)
                except Exception as ack_err:
                    logger.debug("Non-blocking ack skipped: %s", ack_err)
            if s1_runtime is not None:
                t0 = time.time()
                reply, _s1_winner, _s1_ft_ms = s1_runtime.stream_chat_and_speak(
                    text,
                    language=lang,
                    history=history,
                    extra_context=extra_context,
                    endpoint_monotonic=endpoint_monotonic,
                    cancel_event=cancel_event,
                    min_chars=8,
                )
                timings['llm'] = (_s1_ft_ms / 1000.0) if _s1_ft_ms is not None else (time.time() - t0)
                _s1_already_spoke = bool(reply)
                logger.info(
                    "Turn %d: S1 streamed reply winner=%s first_token_ms=%s chars=%d",
                    turn, _s1_winner, _s1_ft_ms, len(reply),
                )
            else:
                t0 = time.time()
                reply = llm.generate(
                    user_message=text,
                    history=history,
                    extra_context=extra_context,
                    tool_result=None,
                    tool_name=None,
                    detected_language=lang,
                )
                timings['llm'] = time.time() - t0
    if turn_manager is not None:
        turn_manager.record_stage_latency("llm_first_token_ms", timings.get('llm', 0.0) * 1000.0)
    spoken_lang = "te" if any("\u0C00" <= ch <= "\u0C7F" for ch in reply) else lang
    # Surface honest action failures visually on Orb error state
    _low_reply = (reply or "").lower()
    if orb is not None and any(
        marker in _low_reply
        for marker in ("didn't open that", "could not verify", "couldn't open", "could not display")
    ):
        try:
            orb.send("error", 0.35)
        except Exception:
            pass
    print(f'\n  [Bujji ({spoken_lang.upper()})] {reply}\n')
    if session is not None:
        session.add_turn(user_text=text, assistant_text=reply, language=spoken_lang, tool_name=tool_name)
    if ltm is not None:
        try:
            ltm.save_turn(user_text=text, assistant_text=reply, language=spoken_lang, tool_name=tool_name)
            logger.debug('Turn %d: LTM saved to SQLite', turn)
        except Exception as e:
            logger.error('Turn %d: LTM.save_turn FAILED: %s', turn, e)
    # ── TTS & Hybrid Turn-Taking ──────────────────────────────────────────
    t0 = time.time()
    mother_enabled = os.environ.get(
        "BUJJI_MOTHER_VOICE_ENABLED", "1"
    ).strip().lower() in {"1", "true", "yes", "on"}
    ack_enabled = os.environ.get(
        "BUJJI_ENABLE_ACK_FILLER", "0"
    ).strip().lower() in {"1", "true", "yes", "on"}
    if ack_enabled and mother_enabled and tool_result is None and not hybrid_turn_manager.is_acknowledging() and hybrid_turn_manager.should_acknowledge(text, tool_name=tool_name):
        logger.info("Turn %d: Queuing immediate local Mother Voice acknowledgement", turn)
        hybrid_turn_manager.play_acknowledgement(language=spoken_lang, is_working=True)
    if _s1_already_spoke:
        timings['tts'] = 0.0
    elif (reply or "").strip() == "[SILENT]":
        # Silent verified action (e.g. changing presentation slides without talking over the presenter).
        timings['tts'] = 0.0
        logger.info("Turn %d: Silent action completed (tool=%s); skipping TTS.", turn, tool_name)
    else:
        try:
            _deliver_reply(
                reply,
                lang=spoken_lang,
                tts_manager=tts_manager,
                speaker=speaker,
                wake_mode=wake_mode,
                mother_enabled=mother_enabled,
                use_hybrid=True,
                orb=orb,
                timings=timings,
                turn_manager=turn_manager,
                tts_streamer=tts_streamer,
                endpoint_monotonic=endpoint_monotonic,
                cancel_event=cancel_event,
                s1_runtime=s1_runtime,
            )
            if s1_runtime is not None and hasattr(s1_runtime, "record_spoken_reply"):
                s1_runtime.record_spoken_reply(reply)
        except Exception as tts_err:
            logger.error("Turn %d: TTS generation or playback failed: %s", turn, tts_err)
            print(f"  [Bujji] (Audio playback error: {tts_err})")
    _gc_and_log("tts+playback")
    total = sum(timings.values())
    if timings:
        stage_str = " ".join(f"{k}_ms={v * 1000:.1f}" for k, v in timings.items())
        logger.info("[LATENCY] turn=%d %s total_ms=%.1f", turn, stage_str, total * 1000)
    if debug_timing:
        mb    = _ram_mb()
        print(f"  ── Turn {turn} timing ──")
        for label, t in timings.items():
            print(_fmt(label, t))
        print(_fmt("TOTAL", total))
        if mb > 0:
            print(f"  {'RAM':22} {mb:6.0f} MB")
        if session is not None:
            print(f"  {'session':22} live={session.live_count} overflow={session.overflow_count}")
        print()
    return True
# ── WhatsApp Remote Companion Listener ──────────────────────────────────────
def _start_whatsapp_remote_companion_listener(stt, tts_manager, speaker, recorder):
    """
    Starts a background daemon thread that monitors incoming WhatsApp VoIP calls.
    Auto-answers authorized callers (configured via env/settings), conducts remote session,
    and returns to idle when the call ends.
    """
    from calls.remote_companion import IncomingCallDetector, remote_call_session
    import threading

    detector = IncomingCallDetector()
    remote_call_session.tts_manager = tts_manager
    remote_call_session.speaker_profile = speaker

    def _monitor():
        logger.info("[RemoteCompanion] Background WhatsApp call detector started.")
        while True:
            try:
                time.sleep(1.0)
                if remote_call_session.is_active:
                    time.sleep(2.0)
                    continue

                call_info = detector.detect_incoming_call()
                if not call_info:
                    continue

                caller = call_info.get("caller", "Unknown")
                is_auth = call_info.get("authorized", False) or detector.is_authorized_caller(caller)
                logger.info("[RemoteCompanion] Detected incoming WhatsApp call from: %r (authorized=%s)", caller, is_auth)

                if is_auth:
                    print(f"\n  📞 [WhatsApp VoIP] INCOMING CALL FROM AUTHORIZED CALLER: {caller}")
                    print("  📞 Auto-answering call hands-free...")
                    accepted = detector.accept_call(call_info)
                    if accepted:
                        time.sleep(1.0)
                        greeting = remote_call_session.start_session(caller)
                        print(f"  📞 Bujji: {greeting}")
                        remote_call_session.run_live_call_loop(stt=stt, recorder=recorder)
                        print("  📞 WhatsApp call ended. Returning to idle listening.\n")
                else:
                    logger.warning("[RemoteCompanion] Unverified caller %r detected.", caller)
            except Exception as e:
                logger.debug("[RemoteCompanion] Monitor loop note: %s", e)

    t = threading.Thread(target=_monitor, name="bujji-wa-listener", daemon=True)
    t.start()
    return t

# ── Phase 3: Wake + Orb + Greeting Integration ────────────────────────────────
import threading as _phase3_threading
from orb_bridge import OrbBridge
from greeting import ensure_greeting_wav, load_greeting_bytes, play_greeting
from wake import (
    ECHO_GUARD_RESUME_DELAY_S,
    GREETING_TO_RECORDER_DELAY_S,
    NO_SPEECH_TIMEOUT,
)


def regen_greeting(voice_sample_path: Optional[str] = None) -> Path:
    """Force-regenerate the offline cached wake greeting WAV via TTSManager."""
    sample_env = os.environ.get("BUJJI_VOICE_SAMPLE", voice_sample_path)
    tts_manager, speaker = build_tts_manager(sample_env)
    return ensure_greeting_wav(tts_manager=tts_manager, speaker=speaker, force=True)


def _run_wake_conversation_session(
    detector: WakeWordDetector,
    recorder: SilenceBasedRecorder,
    orb: Optional[OrbBridge],
    greeting_bytes: Optional[bytes],
    stt: WhisperSTT,
    llm: LLMProvider,
    tts_manager: TTSManager,
    speaker: SpeakerProfile,
    turn_start: int,
    debug_timing: bool,
    session: Optional[SessionMemory],
    summariser: Optional[ContextSummariser],
    ltm,
    in_wake_session: Optional[_phase3_threading.Event] = None,
) -> int:
    """
    Execute a Siri-style hands-free session triggered by the wake word:
      IDLE -> pause wake -> SPEAKING (greeting) -> 250ms echo guard
           -> [LISTENING (8s NO_SPEECH_TIMEOUT) -> THINKING -> SPEAKING -> 250ms]*
           -> IDLE -> resume wake (600ms echo guard).
    """
    turn = turn_start
    detector.pause()
    if in_wake_session is not None:
        in_wake_session.set()

    try:
        if orb is not None:
            orb.send("speaking", 0.45)

        played = play_greeting(
            wav_bytes=greeting_bytes,
            play_fn=lambda b: _deliver_audio(b, orb=orb, use_echo_suppressor=False),
        )
        if not played:
            play_activation_chime()

        # Echo guard: allow greeting playback room reverb to decay before mic open.
        time.sleep(GREETING_TO_RECORDER_DELAY_S)

        while True:
            if orb is not None:
                orb.send("listening", 0.15)
            print("  🎙   Listening...")

            t0 = time.time()
            audio = recorder.record(no_speech_timeout_s=NO_SPEECH_TIMEOUT)
            rec_t = time.time() - t0

            if audio is None:
                print(
                    f"  [Bujji] No speech detected for {NO_SPEECH_TIMEOUT:.0f}s. "
                    "Returning to wake listening.\n"
                )
                break

            turn += 1
            duration_s = len(audio) / 16000
            print(f"  ✓  Recorded {duration_s:.1f}s  [{rec_t:.1f}s total]")

            if orb is not None:
                orb.send("thinking", 0.0)

            _run_turn(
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
            )

            # Echo guard: let reply playback acoustic tail decay before follow-up listen.
            time.sleep(GREETING_TO_RECORDER_DELAY_S)

    finally:
        if orb is not None:
            orb.send("idle", 0.0)
        if in_wake_session is not None:
            in_wake_session.clear()
        detector.resume(echo_guard_delay=ECHO_GUARD_RESUME_DELAY_S)

    return turn


# ── Phase 3: Always-listening loop ─────────────────────────────────────────
def run_phase3_loop(
    voice_sample_path: Optional[str] = None,
    ollama_model:      str           = "qwen2.5:7b",
    debug_timing:      bool          = False,
    trigger_mode:      Optional[str] = None,
    hotkey:            str           = "ctrl+b",
    silence_duration:  float         = 0.6,
    num_ctx:           int           = 2048,
    num_thread:        int           = 4,
    max_exchanges:     int           = 5,
    wake_mode:         bool          = False,
    no_orb:            bool          = False,
):
    """
    Phase 3/4 always-listening loop (memory-optimised + session memory).
    Memory-optimised defaults:
      - Whisper small (not medium):  saves 1 GB
      - num_ctx=2048:                saves ~950 MB KV-cache
      - num_thread=4:                limits CPU/RAM contention
      - gc.collect() between stages: releases temp buffers
    Phase 4 session memory:
      - max_exchanges=5: keeps the last 5 user+Bujji pairs in live history.
        Older turns are summarised into extra_context automatically.
        Raise to 8-10 only if you increase num_ctx to 4096+.
    If still OOM, try: python run.py --model qwen2.5:3b
    """
    print(_BANNER_P3)
    if wake_mode and not trigger_mode:
        trigger_mode = "vosk"
    if trigger_mode:
        os.environ["BUJJI_TRIGGER_MODE"] = trigger_mode
    logger.info("Starting Phase 3 — RAM before load: %.0f MB", _ram_mb())
    print("  Loading models (Whisper small + XTTS lazy + Ollama on-demand)...")
    t_init = time.time()
    # ── BUJJI_LANGUAGE config ─────────────────────────────────────────────
    # "auto"  (default) — auto-detect between English and Telugu only.
    #                      Hindi and other languages are remapped to English.
    # "en"    — pin Whisper to English (faster, no auto-detect overhead).
    # "te"    — pin Whisper to Telugu (ideal if you always speak Telugu).
    bujji_lang = os.environ.get("BUJJI_LANGUAGE", "auto").strip().lower()
    if bujji_lang in ("en", "te"):
        stt_language = bujji_lang   # pin Whisper to this language
        logger.info("BUJJI_LANGUAGE=%s: Whisper pinned to %s", bujji_lang, bujji_lang)
    else:
        stt_language = None         # auto-detect (allowlist enforced post-detection)
        bujji_lang   = "auto"       # normalise for display
        logger.info("BUJJI_LANGUAGE=auto: Whisper auto-detects (English/Telugu only)")
    # ── Load Whisper small (not medium) ───────────────────────────────────
    # medium = ~1.5 GB, small = ~500 MB. Quality is still excellent for
    # conversational speech with a good microphone.
    stt = WhisperSTT(
        model_size=None,                # Use STTConfig (CPU-fast 'base' / CUDA 'large-v3-turbo' / BUJJI_WHISPER_MODEL)
        device="auto",
        compute_type="auto",
        language=stt_language,          # None = auto | "en" | "te"
        beam_size=None,                 # Inherit STTConfig (CPU-tuned fast beam_size=1 / env override)
        confidence_threshold=0.25,
        language_allowlist=ALLOWED_LANGUAGES,   # frozenset({"en", "te"}) — no Hindi
        language_fallback=LANGUAGE_FALLBACK,    # "en"
    )
    logger.info("Whisper '%s' loaded — RAM: %.0f MB", stt.model_size, _ram_mb())
    # Warm STT model in background so first spoken turn avoids cold JIT latency
    if hasattr(stt, "preload_async"):
        stt.preload_async()
    # ── LLM Provider (Gemini / Ollama via factory) ───────────────────────
    num_ctx_env = int(os.environ.get("BUJJI_NUM_CTX", str(num_ctx)))
    llm = create_llm(
        model=ollama_model,
        num_ctx=num_ctx_env,
        num_thread=num_thread,
    )
    # ── TTSManager with lazy XTTS (weights load on first speech call) ─────
    sample_env  = os.environ.get("BUJJI_VOICE_SAMPLE", voice_sample_path)
    tts_manager, speaker = build_tts_manager(sample_env)
    logger.info("TTS manager ready (XTTS lazy) — RAM: %.0f MB", _ram_mb())
    # Only pre-warm the persistent Chatterbox worker when GPU is available or CPU dynamic synthesis is opted in;
    # otherwise CPU laptops save ~2.2 GB RAM and use cached Mother Voice phrase bank + fast EdgeTTS.
    allow_dyn_cpu = os.environ.get("BUJJI_MOTHER_VOICE_DYNAMIC_CPU", "").strip().lower() in {"1", "true", "yes", "on"}
    if "mother_voice" in tts_manager.engines and (_has_usable_gpu() or allow_dyn_cpu):
        logger.info("Pre-warming persistent local Mother Voice worker...")
        mv_eng = tts_manager.engines["mother_voice"]
        if hasattr(mv_eng, "prewarm"):
            import threading as _threading
            _threading.Thread(
                target=mv_eng.prewarm,
                name="bujji-mv-prewarm",
                daemon=True,
            ).start()
    # ── Phase 3 Orb Bridge & Cached Greeting (wake mode only) ───────────────
    orb: Optional[OrbBridge] = None
    greeting_bytes: Optional[bytes] = None
    greeting_status = "disabled"
    in_wake_session = _phase3_threading.Event()
    if wake_mode:
        orb = OrbBridge(enabled=not no_orb)
        orb.start(timeout_s=2.0)

    # ── Startup Version Banner (logs + Orb overlay) ───────────────────────
    try:
        from version_info import build_version_banner

        _banner = build_version_banner(
            continuous_mode=_is_continuous_mode_enabled(),
            stt_model=getattr(stt, "model_size", "unknown"),
            tts_routing_en=tts_manager.routing.get("en", "") if hasattr(tts_manager, "routing") else "",
        )
        _s1_on = _s1_streaming_enabled()
        _log_line = f"{_banner.log_line} | s1_streaming={_s1_on}"
        _short_lbl = f"{_banner.short_label} · s1" if _s1_on else _banner.short_label
        logger.info("%s", _log_line)
        print(f"  {_log_line}")
        if orb is not None and hasattr(orb, "set_meta"):
            orb.set_meta(_short_lbl)
    except Exception as _ver_err:
        logger.warning("Could not emit startup version banner: %s", _ver_err)

    if wake_mode:
        try:
            greeting_path = ensure_greeting_wav(tts_manager=tts_manager, speaker=speaker)
            greeting_bytes = load_greeting_bytes(greeting_path)
            greeting_status = (
                f"ready ({greeting_path.name})"
                if greeting_bytes
                else "missing (chime fallback)"
            )
        except Exception as _greet_err:
            logger.warning("Greeting WAV setup failed (using chime fallback): %s", _greet_err)
            greeting_status = "fallback chime"

    # ── Wake word detector ────────────────────────────────────────────────
    detector = WakeWordDetector(hotkey=hotkey)
    detector.start()

    power_monitor = None
    if wake_mode:
        try:
            from power_monitor import WindowsPowerMonitor

            def _on_system_resume(reason: str) -> None:
                if not in_wake_session.is_set():
                    ok = detector.reopen_stream(refresh_devices=True)
                    logger.info(
                        "[PowerMonitor] Laptop resumed (%s) -> mic stream refreshed=%s",
                        reason,
                        ok,
                    )
                if orb is not None:
                    orb.send("idle", 0.0)

            power_monitor = WindowsPowerMonitor(on_resume=_on_system_resume)
            power_monitor.start()
        except Exception as _pm_err:
            logger.debug("PowerMonitor unavailable: %s", _pm_err)
    # ── Silence-based recorder ────────────────────────────────────────────
    recorder = SilenceBasedRecorder(
        sample_rate=16000,
        silence_duration_s=silence_duration,
        max_duration_s=30.0,
    )
    # ── Phase 4: Session Memory + Summariser ──────────────────────────────
    max_ex = int(os.environ.get("BUJJI_MAX_EXCHANGES", str(max_exchanges)))
    session = SessionMemory(max_exchanges=max_ex)
    # NOTE: Session state is not restored across restarts in this mode.
    # Long-term memories (LTM) are always available via SQLite.
    summariser = ContextSummariser(llm)
    # ── Phase 6: Long-Term Memory (SQLite) ───────────────────────────────
    from core.identity import current_user as _current_user
    user_id  = _current_user()
    ltm      = LongTermMemory(user_id=user_id, session_id=session.session_id, llm=llm)
    logger.info(
        "LTM ready (SQLite): user=%s session=%s max_exchanges=%d",
        user_id, session.session_id, max_ex,
    )
    # ── Phase 6B.1: Scheduler (Reminders / Alarms / Timers) ────────────────────
    # BUG5 fix: use env var instead of hardcoded path
    _db_path = MEMORY_DB
    reminder_store = ReminderStore(user_id=user_id, db_path=_db_path)
    # BUG7 + 3-arg callback: speak reminder with type-specific prefix
    def _speak_reminder(message: str, language: str, event_type: str) -> None:
        """Fire callback — runs in scheduler thread, synthesizes and plays speech."""
        prefix = {"alarm": "Alarm! ", "timer": "Time's up! ", "reminder": ""}.get(event_type, "")
        speech_text = f"{prefix}{message}"
        try:
            wav = tts_manager.generate_speech(
                text=speech_text, language=language, speaker_profile=speaker
            )
            if wake_mode and not in_wake_session.is_set():
                detector.pause()
                try:
                    _deliver_audio(wav, orb=orb)
                finally:
                    if orb is not None:
                        orb.send("idle", 0.0)
                    detector.resume(echo_guard_delay=ECHO_GUARD_RESUME_DELAY_S)
            else:
                play_wav_bytes(wav)
        except Exception as e:
            logger.error("Reminder TTS/playback failed (%s #%s): %s", event_type, message[:30], e)
    reminder_scheduler = ReminderScheduler(
        store         = reminder_store,
        fire_callback = _speak_reminder,   # 3-arg signature (Phase 6B.1)
    )
    reminder_scheduler.start()
    # Register unified scheduler tool at priority 20 (Phase 6B.1)
    # Imported lazily here to avoid circular import at module level
    from tools.schedule_tool import make_schedule_handler
    tool_router.register(Tool(
        name        = "scheduler",
        description = (
            "Sets, lists, or cancels reminders, alarms, and timers. "
            "Handles: 'remind me', 'set alarm', 'set a timer', 'wake me up', "
            "'list alarms', 'cancel timer', 'how much time left'."
        ),
        keywords    = [
            r"\bremind\s+me\b",
            r"\bset\s+(?:an?\s+)?alarm\b",
            r"\balarm\s+(?:at|for|in|after|tomorrow)\b",
            r"\bwake\s+me\s+up\b",
            r"\bset\s+(?:a\s+)?timer\b",
            r"\btimer\s+for\b",
            r"\bstart\s+(?:a\s+)?timer\b",
            r"\blist\s+(?:my\s+)?(?:alarm|reminder|timer)s?\b",
            r"\bcancel\s+(?:all\s+)?(?:alarm|reminder|timer)s?\b",
            r"\bhow\s+(?:much\s+)?time\s+(?:is\s+)?(?:left|remaining)\b",
            r"\breminder\b",
        ],
        handler     = make_schedule_handler(reminder_store),
        priority    = 20,   # Higher than all other tools; catches alarm/timer before LLM
    ))
    from tools.os_assistant import ensure_action_engine
    ensure_action_engine(reminder_store)
    active_reminders = len(reminder_store.list_active())
    print(f"\n  Ready in {time.time()-t_init:.1f}s")
    for _line in startup_banner_lines():
        print(_line)
    print(f"  Trigger  : {detector.mode_description}")
    llm_display = f"{getattr(llm, 'provider_name', 'llm').upper()} ({getattr(llm, 'model', ollama_model)})"
    print(f"  LLM      : {llm_display}")
    mother_on = os.environ.get("BUJJI_MOTHER_VOICE_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}
    if mother_on:
        print(f"  TTS (EN) : Mother Voice  [VC-1 local cloned references + phrase bank]")
        print(f"  TTS (TE) : Mother Voice  [VC-1 local cloned references + phrase bank]")
    else:
        te_voice = os.environ.get("BUJJI_TE_VOICE", "te-IN-MohanNeural")
        print(f"  TTS (EN) : XTTS-v2  [voice cloning, loads on first speech]")
        print(f"  TTS (TE) : Edge Neural TTS  [{te_voice}]")
    print(f"  Memory   : Session history  [max {max_ex} exchanges, auto-summarise]")
    print(f"  Scheduler: {active_reminders} active events  [poll every 5s  alarm|timer|reminder]")
    print(f"  Tools    : {[t.name for t in tool_router._tools]}")
    print(f"  RAM      : {_ram_mb():.0f} MB (before first LLM/TTS call)")
    if wake_mode:
        orb_desc = (
            f"ws://{orb.host}:{orb.port}"
            if (orb is not None and orb.is_running)
            else "disabled (--no-orb / unavailable)"
        )
        print(f"  Orb      : {orb_desc}")
        print(f"  Greeting : {greeting_status}")
        print(
            f"  Timeouts : no_speech={NO_SPEECH_TIMEOUT:.1f}s | "
            f"end_silence={silence_duration:.1f}s"
        )

    # ── WhatsApp Remote Companion background listener ─────────────────────
    try:
        from calls.remote_companion import remote_call_session
        _start_whatsapp_remote_companion_listener(stt, tts_manager, speaker, recorder)
        print("  Remote   : WhatsApp Companion VoIP [auto-answer authorized callers]")
    except Exception as _rc_err:
        logger.debug("Could not start WhatsApp Remote Companion listener: %s", _rc_err)

    print()
    print("  💬 Languages  : English + Telugu  [Hindi is blocked]")
    print("  💡 Tip         : --model qwen2.5:3b to save 2.5 GB if needed")
    print()
    turn = 0
    try:
        while True:
            if 'remote_call_session' in locals() and remote_call_session.is_active:
                time.sleep(1.0)
                continue
            print(f"  💤  Waiting... ({detector.mode_description})")
            triggered = detector.wait_for_trigger()
            if triggered is False:
                break
            if 'remote_call_session' in locals() and remote_call_session.is_active:
                continue

            if wake_mode and _s1_streaming_enabled():
                from voice.runtime import run_s1_continuous_session

                turn = run_s1_continuous_session(
                    detector=detector,
                    recorder=recorder,
                    orb=orb,
                    greeting_bytes=greeting_bytes,
                    stt=stt,
                    llm=llm,
                    tts_manager=tts_manager,
                    speaker=speaker,
                    turn_start=turn,
                    debug_timing=debug_timing,
                    session=session,
                    summariser=summariser,
                    ltm=ltm,
                    in_wake_session=in_wake_session,
                    tool_router=tool_router,
                    run_turn_fn=_run_turn,
                    synthesize_fn=_synthesize_speech_responsive,
                    deliver_audio_fn=_deliver_audio,
                    play_greeting_fn=play_greeting,
                    play_chime_fn=play_activation_chime,
                    greeting_delay_s=GREETING_TO_RECORDER_DELAY_S,
                )
            elif wake_mode and _is_continuous_mode_enabled():
                turn = _run_continuous_conversation_session(
                    detector=detector,
                    recorder=recorder,
                    orb=orb,
                    greeting_bytes=greeting_bytes,
                    stt=stt,
                    llm=llm,
                    tts_manager=tts_manager,
                    speaker=speaker,
                    turn_start=turn,
                    debug_timing=debug_timing,
                    session=session,
                    summariser=summariser,
                    ltm=ltm,
                    in_wake_session=in_wake_session,
                )
            elif wake_mode:
                turn = _run_wake_conversation_session(
                    detector=detector,
                    recorder=recorder,
                    orb=orb,
                    greeting_bytes=greeting_bytes,
                    stt=stt,
                    llm=llm,
                    tts_manager=tts_manager,
                    speaker=speaker,
                    turn_start=turn,
                    debug_timing=debug_timing,
                    session=session,
                    summariser=summariser,
                    ltm=ltm,
                    in_wake_session=in_wake_session,
                )
            else:
                play_activation_chime()
                print("  🎙   Listening...")
                t0    = time.time()
                audio = recorder.record()
                rec_t = time.time() - t0
                if audio is None:
                    print("  [Bujji] No speech detected. Back to listening.\n")
                    play_error_chime()
                    continue
                turn += 1
                duration_s = len(audio) / 16000
                print(f"  ✓  Recorded {duration_s:.1f}s  [{rec_t:.1f}s total]")
                success = _run_turn(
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
                )
                play_done_chime()
    except KeyboardInterrupt:
        print("\n\n  [Bujji] Goodbye. ✓")
    finally:
        if power_monitor is not None:
            power_monitor.stop()
        detector.stop()
        reminder_scheduler.stop()
        reminder_store.close()
        if orb is not None:
            orb.send("idle", 0.0)
            orb.stop()
def _s1_streaming_enabled() -> bool:
    """True only when BUJJI_S1_STREAMING feature flag is explicitly enabled."""
    try:
        from voice.runtime import s1_streaming_enabled

        return s1_streaming_enabled()
    except Exception:
        return False


def _is_continuous_mode_enabled() -> bool:
    """True only when CONTINUOUS_MODE feature flag is explicitly enabled via env/settings."""
    raw = os.environ.get("CONTINUOUS_MODE")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    try:
        from config.settings import settings

        return bool(getattr(settings, "CONTINUOUS_MODE", False))
    except Exception:
        return False


def _run_continuous_conversation_session(
    *,
    detector,
    recorder,
    orb,
    greeting_bytes,
    stt,
    llm,
    tts_manager,
    speaker,
    turn_start: int,
    debug_timing: bool,
    session,
    summariser,
    ltm,
    in_wake_session: threading.Event,
) -> int:
    """Continuous conversation session wrapper guarded by CONTINUOUS_MODE=true.

    Delegates turn execution while tracking explicit TurnManager states, Orb live
    transcript/acting updates, silence timeout, and SQLite per-turn latency metrics.
    """
    from tts.reply_cache import ReplyAudioCache
    from tts.streamer import StreamingTTSPlayer, play_wav_bytes_interruptible
    from voice.contracts import TurnState
    from voice.metrics_store import TurnMetricsStore
    from voice.turn_manager import TurnManager

    timeout_s = float(os.environ.get("CONTINUOUS_SILENCE_TIMEOUT_S", "60"))
    db_override = os.environ.get("TURN_METRICS_DB_PATH", "").strip() or None
    metrics_store = TurnMetricsStore(db_path=db_override)

    def _on_state(ev) -> None:
        if orb is not None:
            level = 0.25 if ev.to_state in (TurnState.LISTENING, TurnState.SPEAKING) else 0.0
            orb.send(ev.to_state.value, level)

    tts_streamer_holder: dict[str, StreamingTTSPlayer] = {}

    def _cancel_output() -> None:
        player = tts_streamer_holder.get("player")
        if player is not None:
            player.stop()

    tm = TurnManager(
        silence_timeout_s=timeout_s,
        metrics_store=metrics_store,
        on_state_change=_on_state,
        on_cancel_output=_cancel_output,
    )
    active_en_engine = os.environ.get("BUJJI_TTS_EN", "edge").strip().lower() or "edge"
    if os.environ.get("BUJJI_MOTHER_VOICE_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}:
        active_en_engine = f"mother+{os.environ.get('BUJJI_ENGLISH_TTS_FALLBACK', 'edge_tts')}"
    reply_cache = ReplyAudioCache(max_entries=64, max_chars=160)
    tts_streamer = StreamingTTSPlayer(
        synthesize_fn=lambda text, lang: _synthesize_speech_responsive(
            tts_manager, text=text, language=lang, speaker=speaker, wake_mode=True
        ),
        play_fn=lambda wav, ev: play_wav_bytes_interruptible(wav, ev),
        is_turn_active=tm.is_turn_active,
        reply_cache=reply_cache,
        cache_engine_name=active_en_engine,
        on_first_audio=(
            lambda tid, ms: tm.record_stage_latency("first_audio_ms", ms)
            if tm.is_turn_active(tid)
            else None
        ),
        on_speaking_change=(
            (lambda active: orb.send("speaking" if active else "listening", 0.35 if active else 0.15))
            if orb is not None
            else None
        ),
    )
    tts_streamer_holder["player"] = tts_streamer

    start_state = TurnState.SPEAKING if greeting_bytes is not None else TurnState.LISTENING
    token = tm.open_session(reason="wake_word", start_state=start_state)
    turn = turn_start
    in_wake_session.set()
    try:
        if greeting_bytes is not None:
            try:
                played = play_greeting(
                    wav_bytes=greeting_bytes,
                    play_fn=lambda b: _deliver_audio(b, orb=orb, use_echo_suppressor=False),
                )
                if not played:
                    play_activation_chime()
                time.sleep(GREETING_TO_RECORDER_DELAY_S)
            except Exception as exc:
                # A greeting failure must never kill the continuous session.
                logger.warning("Greeting playback failed; continuing to LISTENING: %s", exc)
            finally:
                if tm.session_active and tm.state != TurnState.LISTENING:
                    tm.transition(TurnState.LISTENING, reason="greeting_done")

        while tm.session_active:
            if tm.check_timeout():
                print("  [Bujji] Silence timeout — returning to standby.")
                break
            audio = recorder.record()
            if audio is None:
                if tm.check_timeout():
                    break
                continue
            # Honest endpointing: use SilenceBasedRecorder.last_endpoint_ms (trailing silence only),
            # never the total idle-wait + user-speaking duration.
            endpoint_ms = getattr(recorder, "last_endpoint_ms", None)
            endpoint_mono = getattr(recorder, "last_finalized_monotonic", None) or time.perf_counter()
            if endpoint_ms is not None:
                tm.record_stage_latency("endpoint_ms", endpoint_ms)
            tm.touch_activity()
            tm.transition(TurnState.THINKING, reason="utterance_captured")
            turn += 1
            try:
                ok = _run_turn(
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
                    tts_streamer=tts_streamer,
                    endpoint_monotonic=endpoint_mono,
                    cancel_event=token.cancel_event,
                )
                tm.record_stage_latency("total_turn_ms", (time.perf_counter() - endpoint_mono) * 1000.0)
                if not token.is_cancelled:
                    tm.finish_turn(outcome="completed" if ok else "failed")
            except Exception as exc:
                logger.exception("Continuous turn %d failed: %s", turn, exc)
                if not token.is_cancelled:
                    tm.finish_turn(outcome="crashed")
            if tm.session_active:
                if token.is_cancelled and tm.active_token is not None:
                    token = tm.active_token
                else:
                    token = tm.start_new_turn(reason="next_turn")
        return turn
    finally:
        tts_streamer.shutdown()
        if tm.session_active:
            tm.close_session(reason="session_exit")
        in_wake_session.clear()


# ── Phase 2: Push-to-talk (debug/fallback) ─────────────────────────────────
def run_push_to_talk_loop(
    voice_sample_path: Optional[str] = None,
    ollama_model:      str           = "qwen2.5:7b",
    debug_timing:      bool          = False,
    num_ctx:           int           = 2048,
    num_thread:        int           = 4,
):
    """Phase 2 push-to-talk loop. Preserved as --push-to-talk debug mode."""
    print(_BANNER_P2)
    print("  Loading models...")
    t_init = time.time()
    stt = WhisperSTT(
        model_size="small",
        device="cpu",
        compute_type="int8",
        language=None,
        beam_size=None,
    )
    llm = create_llm(
        model=ollama_model,
        num_ctx=num_ctx,
        num_thread=num_thread,
    )
    tts_manager, speaker = build_tts_manager(
        voice_sample_path or os.environ.get("BUJJI_VOICE_SAMPLE")
    )
    recorder = PushToTalkRecorder(sample_rate=16000)
    print(f"\n  Ready in {time.time()-t_init:.1f}s. Ctrl-C to exit.")
    turn = 0
    while True:
        try:
            audio = recorder.record()
            if audio is None:
                continue
            turn += 1
            _run_turn(
                audio=audio, stt=stt, llm=llm,
                tts_manager=tts_manager, speaker=speaker,
                turn=turn, debug_timing=debug_timing,
            )
            play_done_chime()
        except KeyboardInterrupt:
            print("\n\n  [Bujji] Goodbye. ✓")
            break
        except Exception as e:
            logger.exception("Voice loop error on turn %d: %s", turn, e)
            print(f"\n  [ERROR] {e}\n  Continuing...\n")
# ── Entry point (called by run.py) ─────────────────────────────────────────
def run_voice_loop(
    voice_sample_path: Optional[str] = None,
    ollama_model:      str           = "qwen2.5:7b",
    debug_timing:      bool          = False,
    push_to_talk:      bool          = False,
    trigger_mode:      Optional[str] = None,
    hotkey:            str           = "ctrl+b",
    silence_duration:  float         = 0.6,
    num_ctx:           int           = 2048,
    num_thread:        int           = 4,
    max_exchanges:     int           = 5,
    wake_mode:         bool          = False,
    no_orb:            bool          = False,
):
    """Routes to Phase 3/4 (default) or Phase 2 (--push-to-talk)."""
    if push_to_talk:
        run_push_to_talk_loop(
            voice_sample_path=voice_sample_path,
            ollama_model=ollama_model,
            debug_timing=debug_timing,
            num_ctx=num_ctx,
            num_thread=num_thread,
        )
    else:
        run_phase3_loop(
            voice_sample_path=voice_sample_path,
            ollama_model=ollama_model,
            debug_timing=debug_timing,
            trigger_mode=trigger_mode,
            hotkey=hotkey,
            silence_duration=silence_duration,
            num_ctx=num_ctx,
            num_thread=num_thread,
            max_exchanges=max_exchanges,
            wake_mode=wake_mode,
            no_orb=no_orb,
        )
# ── Diagnostics ─────────────────────────────────────────────────────────────
def diagnose_voice(wav_path: str):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    path = Path(wav_path)
    if not path.exists():
        print(f"File not found: {wav_path}")
        sys.exit(1)
    try:
        data, sr = sf.read(str(path), dtype="float32")
    except Exception as e:
        print(f"Cannot read '{wav_path}': {e}")
        sys.exit(1)
    mono     = data if data.ndim == 1 else data.mean(axis=1)
    duration = len(mono) / sr
    rms      = float(np.sqrt(np.mean(mono ** 2)))
    peak     = float(np.abs(mono).max())
    rms_db   = 20 * np.log10(rms + 1e-10)
    print(f"\n{'═'*58}")
    print("  BUJJI — Voice Reference Diagnostic")
    print(f"{'═'*58}")
    print(f"  File:        {path.name}")
    print(f"  Duration:    {duration:.1f}s")
    print(f"  Sample rate: {sr} Hz")
    print(f"  Channels:    {'mono' if data.ndim == 1 else data.shape[1]}")
    print(f"  Peak:        {peak:.3f}")
    print(f"  RMS:         {rms_db:.1f} dBFS")
    print()
    ok, warn = [], []
    if duration < 10:   warn.append(f"Too short ({duration:.1f}s). Need ≥10s, ideally 20-30s.")
    else:               ok.append(f"Duration {duration:.1f}s ✓")
    if sr < 16000:      warn.append(f"Sample rate {sr} Hz too low. Resample to ≥22050 Hz.")
    elif sr < 22050:    ok.append(f"Sample rate {sr} Hz (acceptable; 22050+ preferred)")
    else:               ok.append(f"Sample rate {sr} Hz ✓")
    if peak < 0.1:      warn.append("Too quiet. Record closer to mic or raise gain.")
    elif peak > 0.97:   warn.append("Clipping detected. Lower gain and re-record.")
    else:               ok.append(f"Peak level {peak:.2f} ✓")
    if ok:
        print("  ✓ Good:")
        for m in ok: print(f"    {m}")
    if warn:
        print("\n  ⚠ Issues:")
        for m in warn: print(f"    {m}")
    print("""
  Tips:
    Denoise:  ffmpeg -i in.wav -af "afftdn=nf=-25" out.wav
    Trim:     ffmpeg -i in.wav -af silenceremove=1:0:-50dB:1:5:-50dB out.wav
    To mono:  ffmpeg -i in.wav -ac 1 out.wav
    """)
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Bujji Phase 3")
    ap.add_argument("--voice-sample", default=None)
    ap.add_argument("--model",        default="qwen2.5:7b")
    ap.add_argument("--diagnose-voice", metavar="WAV", default=None)
    ap.add_argument("--debug-timing", action="store_true")
    ap.add_argument("--push-to-talk", action="store_true")
    ap.add_argument("--trigger",      default=None)
    ap.add_argument("--hotkey",       default="ctrl+b")
    ap.add_argument("--silence",      type=float, default=1.3)
    ap.add_argument("--num-ctx",      type=int, default=2048)
    ap.add_argument("--num-thread",   type=int, default=4)
    ap.add_argument("--wake",         action="store_true")
    ap.add_argument("--no-orb",       action="store_true")
    args = ap.parse_args()
    if args.diagnose_voice:
        diagnose_voice(args.diagnose_voice)
    else:
        run_voice_loop(
            voice_sample_path=args.voice_sample or os.environ.get("BUJJI_VOICE_SAMPLE"),
            ollama_model=args.model,
            debug_timing=args.debug_timing,
            push_to_talk=args.push_to_talk,
            trigger_mode=args.trigger,
            hotkey=args.hotkey,
            silence_duration=args.silence,
            num_ctx=args.num_ctx,
            num_thread=args.num_thread,
            wake_mode=args.wake,
            no_orb=args.no_orb,
        )
