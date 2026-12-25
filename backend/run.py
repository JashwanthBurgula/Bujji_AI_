"""
run.py -- Bujji canonical entry point.

Always run this instead of voice_loop.py directly.
Ensures the active backend directory is first on sys.path.

── Usage ──────────────────────────────────────────────────────────────────

  cd D:/AI_Bujji/Bujji_AI/backend

  # Normal — always-listening, Ctrl+B to activate:
  python run.py

  # If you get RAM errors: use a smaller model (2 GB vs 4.5 GB for 7b):
  python run.py --model qwen2.5:3b

  # Language modes (set via --lang or BUJJI_LANGUAGE env var):
  python run.py --lang auto   # auto-detect English or Telugu (default, no Hindi)
  python run.py --lang en     # always English (fastest)
  python run.py --lang te     # always Telugu

  # Or set once in .env:
  #   BUJJI_LANGUAGE=auto

  # Even smaller if needed:
  python run.py --model qwen2.5:1.5b

  # Use Enter key trigger instead of Ctrl+B (no pynput needed):
  python run.py --trigger enter

  # Phase 2 push-to-talk mode (debug):
  python run.py --push-to-talk

  # See per-turn latency and RAM usage:
  python run.py --debug-timing

  # Tune memory:
  python run.py --num-ctx 1024 --num-thread 2

  # Phase 5 — start as HTTP/WebSocket API server:
  python run.py --serve                        # default: http://127.0.0.1:8000
  python run.py --serve --port 8080            # custom port
  python run.py --serve --host 0.0.0.0         # expose on LAN (use carefully)
  python run.py --serve --api-no-tts           # text-only replies (faster)

  # Phase 4 session memory (number of exchanges Bujji remembers this session):
  python run.py --max-history 5   # default: remember last 5 exchanges
  python run.py --max-history 8   # longer memory (needs --num-ctx 4096)

  # Or set once in .env:
  #   BUJJI_MAX_EXCHANGES=5

  # Diagnose voice recording:
  python run.py --diagnose-voice D:/recordings/mom.wav

── Memory targets ─────────────────────────────────────────────────────────

  Whisper small (int8):  ~500 MB   (loaded at startup)
  qwen2.5:7b KV-cache:   ~64 MB   (num_ctx=2048, separate Ollama process)
  qwen2.5:7b weights:   ~4.5 GB   (loaded by Ollama on first LLM call)
  XTTS-v2:              ~3.5 GB   (lazy, loads on first TTS call)
  OS + Python:          ~2.0 GB
  Peak total:          ~10.5 GB   ← safe on 16 GB

  If still OOM: --model qwen2.5:3b reduces LLM to ~2 GB.
"""
import atexit
import os
import pathlib
import sys

_here = pathlib.Path(__file__).resolve().parent
project_root = _here.parent

# Ensure backend is searched FIRST and ONLY root added.
# Do NOT add project_root to sys.path — it contains legacy
# packages (memory/, database/, etc.) that shadow the real implementations
# in backend/. env_setup.py handles path setup correctly.
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))


def _rotate_log_if_large(log_path: pathlib.Path, max_bytes: int = 5 * 1024 * 1024) -> None:
    """Rotate autostart/headless backend log once it exceeds max_bytes."""
    try:
        if log_path.is_file() and log_path.stat().st_size >= max_bytes:
            backup = log_path.with_suffix(".log.1")
            if backup.exists():
                backup.unlink()
            log_path.replace(backup)
    except OSError:
        pass


def _configure_stdio_and_logs(root_dir: pathlib.Path, *, force_log_file: bool = False) -> None:
    """
    Make stdout/stderr safe when launched via pythonw.exe (where sys.stdout/stderr may
    be None) or Windows consoles lacking UTF-8 for Unicode banners/Telugu text.
    """
    if "PYTEST_CURRENT_TEST" in os.environ:
        return

    log_dir = root_dir / "Bujji" / "logs"
    need_file = force_log_file or sys.stdout is None or sys.stderr is None
    if need_file:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "backend.log"
            _rotate_log_if_large(log_path)
            stream = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
            atexit.register(stream.close)
            if force_log_file or sys.stdout is None:
                sys.stdout = stream
            if force_log_file or sys.stderr is None:
                sys.stderr = stream
        except OSError:
            pass

    if sys.stdin is None:
        try:
            stdin_stream = open(os.devnull, "r", encoding="utf-8")
            atexit.register(stdin_stream.close)
            sys.stdin = stdin_stream
        except OSError:
            pass

    for handle in (sys.stdout, sys.stderr):
        try:
            if handle is not None and hasattr(handle, "reconfigure"):
                handle.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _acquire_wake_single_instance(
    root_dir: pathlib.Path,
    mutex_name: str = "Local\\BujjiAI_WakeBackend",
):
    """
    Prevent duplicate wake-word backends from racing on the microphone or WS port 8765.
    Returns an opaque handle/token on success, or None if another wake instance is active.
    """
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_err = kernel32.GetLastError()
        if not handle or last_err == 183:  # ERROR_ALREADY_EXISTS
            if handle:
                kernel32.CloseHandle(handle)
            return None

        pid_path = root_dir / "Bujji" / "logs" / "backend.pid"
        try:
            pid_path.parent.mkdir(parents=True, exist_ok=True)
            pid_path.write_text(str(os.getpid()), encoding="utf-8")
        except OSError:
            pass

        def _release():
            try:
                if pid_path.is_file() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    pid_path.unlink()
            except OSError:
                pass
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass

        atexit.register(_release)
        return handle

    return object()


_configure_stdio_and_logs(project_root)

if (
    __name__ == "__main__"
    and "--wake" in sys.argv
    and "PYTEST_CURRENT_TEST" not in os.environ
    and os.environ.get("BUJJI_ALLOW_MULTI_INSTANCE", "") != "1"
):
    _early_instance_lock = _acquire_wake_single_instance(project_root)
    if _early_instance_lock is None:
        print("  [Bujji] Wake-word backend is already running; skipping duplicate launch.")
        raise SystemExit(0)

if __name__ == "__main__":
    import argparse
    import os

    ap = argparse.ArgumentParser(
        description="Bujji — voice-first AI assistant",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Trigger modes:
  hotkey       (default) Press Ctrl+B to activate Bujji.
  vosk         Offline wake-word ("Bujji") via Vosk Indian English acoustic match.
  enter        Press Enter (no pynput required, good for servers/terminals).
  openwakeword Say the wake word (requires Bujji.onnx in models/wake_word/).

Memory tips:
  If you get OOM errors, use: --model qwen2.5:3b  (uses ~2 GB instead of 4.5 GB)
  Or reduce context:          --num-ctx 1024
        """,
    )
    ap.add_argument("--voice-sample",   default=None,
                    help="Path to WAV file for voice cloning")
    ap.add_argument("--model",          default="qwen2.5:7b",
                    help="Ollama model (default: qwen2.5:7b). Try qwen2.5:3b if OOM.")
    ap.add_argument("--diagnose-voice", metavar="WAV_PATH", default=None,
                    help="Analyse a WAV recording for voice cloning quality")
    ap.add_argument("--debug-timing",   action="store_true",
                    help="Print per-turn latency and RAM usage breakdown")
    ap.add_argument("--push-to-talk",   action="store_true",
                    help="Phase 2 mode: press Enter to start/stop recording")
    ap.add_argument("--trigger",        default=None,
                    choices=["hotkey", "vosk", "openwakeword", "enter"],
                    help="Wake trigger mode (default: hotkey / Ctrl+B; vosk with --wake)")
    ap.add_argument("--wake",           action="store_true",
                    help="Hands-free Siri-style wake mode: Vosk 'Bujji' wake, Orb WebSocket bridge, greeting, 8s no-speech timeout")
    ap.add_argument("--no-orb",         action="store_true",
                    help="Disable the local Orb WebSocket bridge when running with --wake")
    ap.add_argument("--startup-delay",  type=float, default=0.0,
                    help="Optional seconds to wait before initializing audio/models (useful on Windows boot logon)")
    ap.add_argument("--regen-greeting", action="store_true",
                    help="Regenerate cached backend/assets/yes_sir.wav offline via TTSManager and exit")
    ap.add_argument("--hotkey",         default="ctrl+b",
                    help="Hotkey to activate Bujji (default: ctrl+b)")
    ap.add_argument("--mother-voice",   action="store_true",
                    help="Enable Bujji VC-1 Local Mother Voice architecture")
    ap.add_argument("--silence",        type=float, default=0.60,
                    help="Seconds of silence before auto-stop (default: 0.60)")
    ap.add_argument("--lang",           default=None,
                    choices=["auto", "en", "te"],
                    help="Language mode: auto (English+Telugu only, default), "
                         "en (English only), te (Telugu only). "
                         "Hindi is always blocked. Also settable via BUJJI_LANGUAGE in .env.")
    ap.add_argument("--remote-companion", action="store_true",
                    help="Run dedicated WhatsApp VoIP Remote Companion standalone runner")
    ap.add_argument("--serve",          action="store_true",
                    help="Run as HTTP/WebSocket API server (Phase 5) instead of voice loop")
    ap.add_argument("--host",           default="127.0.0.1",
                    help="API server host (default: 127.0.0.1 — local only)")
    ap.add_argument("--port",           type=int, default=8000,
                    help="API server port (default: 8000)")
    ap.add_argument("--api-no-tts",     action="store_true",
                    help="Disable TTS audio in API responses (faster text-only)")
    ap.add_argument("--max-history",    type=int, default=5,
                    help="Session memory: number of exchanges to keep in live history "
                         "(default: 5). Older turns are auto-summarised. "
                         "Increase only if you also raise --num-ctx. "
                         "Also settable via BUJJI_MAX_EXCHANGES in .env.")
    ap.add_argument("--num-ctx",        type=int, default=2048,
                    help="Ollama KV-cache context window (default: 2048). "
                         "Lower = less RAM. Raise for longer conversations.")
    ap.add_argument("--num-thread",     type=int, default=4,
                    help="CPU threads for Ollama inference (default: 4)")
    args = ap.parse_args()

    if args.diagnose_voice:
        from voice_loop import diagnose_voice
        diagnose_voice(args.diagnose_voice)

    elif args.regen_greeting:
        import os as _os
        if args.mother_voice:
            _os.environ["BUJJI_MOTHER_VOICE_ENABLED"] = "1"
        if args.lang:
            _os.environ["BUJJI_LANGUAGE"] = args.lang
        from voice_loop import regen_greeting
        out_path = regen_greeting(
            voice_sample_path=args.voice_sample or os.environ.get("BUJJI_VOICE_SAMPLE")
        )
        print(f"  ✓ Greeting WAV regenerated: {out_path}")

    elif args.remote_companion:
        from scripts.run_remote_companion import main as companion_main
        companion_main()

    elif args.serve:
        # ── Phase 5: FastAPI server mode ─────────────────────────────────
        import os
        if args.api_no_tts:
            os.environ["BUJJI_API_NO_TTS"] = "1"
        # Pass model config through env vars so api/main.py picks them up
        os.environ.setdefault("OLLAMA_MODEL",          args.model)
        os.environ.setdefault("BUJJI_NUM_CTX",         str(args.num_ctx))
        os.environ.setdefault("BUJJI_NUM_THREAD",      str(args.num_thread))
        os.environ.setdefault("BUJJI_MAX_EXCHANGES",   str(args.max_history))
        if args.lang:
            os.environ["BUJJI_LANGUAGE"] = args.lang
        if args.voice_sample:
            os.environ["BUJJI_VOICE_SAMPLE"] = args.voice_sample

        try:
            import uvicorn
        except ImportError:
            print("ERROR: uvicorn not installed. Run:  pip install 'uvicorn[standard]'")
            raise SystemExit(1)

        print(f"\n  Starting Bujji API server…")
        print(f"  http://{args.host}:{args.port}")
        print(f"  Docs:  http://{args.host}:{args.port}/docs")
        print(f"  WS:    ws://{args.host}:{args.port}/ws/voice/{{session_id}}")
        print()
        uvicorn.run(
            "api.main:app",
            host=args.host,
            port=args.port,
            log_level="info",
            reload=False,
        )

    else:
        # ── Voice loop mode ───────────────────────────────────────────────
        import os as _os
        import time as _time

        if (
            args.wake
            and "PYTEST_CURRENT_TEST" not in _os.environ
            and _os.environ.get("BUJJI_ALLOW_MULTI_INSTANCE", "") != "1"
            and "_early_instance_lock" not in globals()
        ):
            _instance_lock = _acquire_wake_single_instance(project_root)
            if _instance_lock is None:
                print("  [Bujji] Wake-word backend is already running; skipping duplicate launch.")
                raise SystemExit(0)

        if args.startup_delay and args.startup_delay > 0:
            print(f"  [Bujji] Boot startup settle delay: {args.startup_delay:.1f}s ...", flush=True)
            _time.sleep(args.startup_delay)

        if args.mother_voice:
            _os.environ["BUJJI_MOTHER_VOICE_ENABLED"] = "1"
        if args.lang:
            _os.environ["BUJJI_LANGUAGE"] = args.lang
        from voice_loop import run_voice_loop
        run_voice_loop(
            voice_sample_path = args.voice_sample or os.environ.get("BUJJI_VOICE_SAMPLE"),
            ollama_model      = args.model,
            debug_timing      = args.debug_timing,
            push_to_talk      = args.push_to_talk,
            trigger_mode      = args.trigger,
            hotkey            = args.hotkey,
            silence_duration  = args.silence,
            num_ctx           = args.num_ctx,
            num_thread        = args.num_thread,
            max_exchanges     = args.max_history,
            wake_mode         = args.wake,
            no_orb            = args.no_orb,
        )
