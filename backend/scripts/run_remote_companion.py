"""
scripts/run_remote_companion.py -- Dedicated WhatsApp VoIP Remote Companion runner.

Enables hands-free live testing and operation of Bujji over WhatsApp audio calls:
- Checks & launches WhatsApp Desktop
- Whitelists authorized callers from config/whatsapp.json
- Deep WebView2 UIA inspection to extract incoming caller ID
- Auto-answers incoming calls
- Speaks executive greetings & reports in Mother Voice / Edge Neural
- Executes Autonomous OS, Terminal, Copilot, and CodeForge commands over VoIP
- Cleanly terminates the call upon request
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# Ensure UTF-8 stdout on Windows console (handles emojis like 🖤 without charmap crashes)
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Add backend directory to path
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

import env_setup
from actions.app_launcher import launch_app
from calls.remote_companion import IncomingCallDetector, RemoteCompanionConfig, remote_call_session
from stt.silence_detector import SilenceBasedRecorder
from stt.whisper_stt import WhisperSTT, ALLOWED_LANGUAGES, LANGUAGE_FALLBACK
from voice_loop import build_tts_manager

BANNER = """
╔══════════════════════════════════════════════════════╗
║     B U J J I  —  WhatsApp VoIP Remote Companion     ║
║           Hands-Free Autonomous Remote PC            ║
╚══════════════════════════════════════════════════════╝
"""


def main():
    print(BANNER)
    config = RemoteCompanionConfig.load()
    print("  📋 Security Whitelist:")
    for auth in config.authorized_callers:
        print(f"     • {auth}")
    print()

    # 1. Ensure WhatsApp Desktop is open
    detector = IncomingCallDetector(config=config)
    print("  🔍 Checking WhatsApp Desktop status...")
    try:
        import psutil
        wa_running = any("whatsapp" in (p.info["name"] or "").lower() for p in psutil.process_iter(["name"]))
        if not wa_running:
            print("  🚀 Launching WhatsApp Desktop...")
            launch_app("whatsapp")
            time.sleep(3.0)
        else:
            print("  ✓  WhatsApp Desktop is running.")
    except Exception as e:
        print(f"  Note: {e}")

    # 2. Initialize Whisper STT (small) tuned for real-time VoIP audio calls
    print("  🎙  Loading Whisper STT (small, CPU int8)...")
    stt = WhisperSTT(
        model_size="small",
        device="cpu",
        compute_type="int8",
        language=None,  # auto-detect
        beam_size=1,  # Fast greedy decoding (<1.5s latency on CPU)
        vad_filter=False,  # VoIPAudioBridge handles VAD; Silero VAD strips phone audio
        temperature=(0.0,),  # Zero hallucination fallback
        confidence_threshold=0.20,
        language_allowlist=ALLOWED_LANGUAGES,
        language_fallback=LANGUAGE_FALLBACK,
    )
    # Priming prompts and greedy parameters for ultra-responsive PC commands
    stt._transcriber.config.vad_filter = False
    stt._transcriber.config.beam_size = 1
    stt._transcriber.config.best_of = 1
    stt._transcriber.config.temperature = (0.0,)
    stt._transcriber.config.condition_on_previous_text = False
    stt._transcriber.config.initial_prompt = (
        "Hello Sir, open YouTube, check CPU usage, launch notepad, play music, open folder, take screenshot, what is the time."
    )
    print("  ✓  Whisper STT ready (VoIP optimized: beam_size=1, vad_filter=False).")

    # 3. Initialize TTS
    print("  🔊 Initializing Mother Voice / Neural TTS...")
    os.environ["BUJJI_MOTHER_VOICE_ENABLED"] = "1"
    tts_manager, speaker = build_tts_manager()
    remote_call_session.tts_manager = tts_manager
    remote_call_session.speaker_profile = speaker
    remote_call_session.detector = detector
    print("  ✓  TTS Engine ready.")

    # 4. Initialize Full-Duplex VoIP Audio Bridge
    from calls.voip_audio import voip_audio_bridge
    print(f"  ✓  In-Call Stream (CABLE Input):   {getattr(voip_audio_bridge.cable_speaker, 'name', 'Not found')}")
    print(f"  ✓  PC Speakers:                   {getattr(voip_audio_bridge.realtek_speaker, 'name', 'Not found')}")
    print(f"  ✓  Call Voice Capture (Loopback): {getattr(voip_audio_bridge.loopback_mic, 'name', 'Not found')}")
    print("  ✓  Full-duplex VoIP audio bridge is ACTIVE!")

    # 5. Route Windows Default Communications Recording Device to CABLE Output
    from calls.audio_endpoint_manager import audio_endpoint_manager
    print("  🎙  Configuring Windows VoIP audio routing...")
    if audio_endpoint_manager.route_to_virtual_cable():
        print("  ✓  WhatsApp audio routed directly to virtual cable (pure in-call audio).")

    print("\n" + "=" * 58)
    print("  🟢 Bujji WhatsApp Remote Companion is LIVE & STANDBY")
    print("  📞 Call your PC from your authorized phone now!")
    print("  Press Ctrl+C to stop.")
    print("=" * 58 + "\n")

    poll_count = 0
    try:
        while True:
            time.sleep(0.8)
            poll_count += 1
            if poll_count % 15 == 0:
                print("  [Standby] Monitoring incoming WhatsApp calls...", flush=True)

            call_info = detector.detect_incoming_call()
            if not call_info:
                continue

            caller = call_info.get("caller", "Unknown")
            is_auth = call_info.get("authorized", False) or detector.is_authorized_caller(caller)
            candidates = call_info.get("candidates", [])

            print(f"\n  ⚡ INCOMING CALL DETECTED!")
            print(f"  📞 Caller Identity: {caller!r}")
            print(f"  📋 UI Elements Seen: {candidates}")

            # If not immediately recognized, wait 1.0s to allow WebView2 DOM hydration
            if not is_auth:
                print("  ⏳ Waiting 1.0s for WhatsApp DOM to finish rendering...")
                time.sleep(1.0)
                recheck = detector.detect_incoming_call()
                if recheck:
                    call_info = recheck
                    caller = recheck.get("caller", caller)
                    is_auth = recheck.get("authorized", False) or detector.is_authorized_caller(caller)
                    candidates = recheck.get("candidates", candidates)
                    print(f"  🔄 Re-scan: Caller={caller!r}, Authorized={is_auth}")

            if is_auth:
                print(f"  ✓ Caller {caller!r} is AUTHORIZED.")
                print("  📞 Auto-answering call hands-free...")
                accepted = detector.accept_call(call_info)
                if accepted:
                    time.sleep(1.2)
                    greeting = remote_call_session.start_session(caller)
                    print(f"\n  [Bujji Spoke]: {greeting}\n")
                    remote_call_session.run_live_call_loop(stt=stt)
                    print("\n  [Call Ended] Returning to standby listening...\n")
                else:
                    print("  ⚠️ Failed to invoke Accept button.")
            else:
                print(f"  ⛔ Caller {caller!r} is not in authorized list.")
                print(f"  💡 If this is your number, add {caller!r} to config/whatsapp.json.")
                # Do NOT auto-decline immediately; let it ring so user has time to inspect
                time.sleep(2.5)

    except KeyboardInterrupt:
        print("\n\n  Exiting Remote Companion. Goodbye Sir!")
    finally:
        audio_endpoint_manager.restore_defaults()


if __name__ == "__main__":
    main()
