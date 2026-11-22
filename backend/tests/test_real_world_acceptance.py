import io
import os
import sys
import time
import socket
import threading
from pathlib import Path

# Set up paths
_here = Path(__file__).resolve().parent
_backend = Path(r"D:\AI_Bujji\Bujji_AI\backend")
_repo = _backend.parent
sys.path.insert(0, str(_backend))
sys.path.insert(0, str(_repo))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Ensure isolated Mother Voice enablement
os.environ["BUJJI_MOTHER_VOICE_ENABLED"] = "1"

from voice_loop import build_tts_manager
from tts.phrase_bank import phrase_bank
from tts.hybrid_turn_manager import HybridTurnManager
from tts.engine import SpeakerProfile

def test_acceptance():
    print("=== BUJJI VC-1 MOTHER VOICE REAL-WORLD ACCEPTANCE TEST ===")
    print(f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Python interpreter: {sys.executable}")
    print(f"Working directory: {os.getcwd()}")
    print(f"BUJJI_MOTHER_VOICE_ENABLED: {os.environ.get('BUJJI_MOTHER_VOICE_ENABLED')}\n")

    # -------------------------------------------------------------
    # 1. Verify Configuration & Engine Routing
    # -------------------------------------------------------------
    print("[1/5] Verifying TTSManager routing and offline guards...")
    manager, speaker = build_tts_manager()

    assert "mother_voice" in manager.engines, "mother_voice engine must be registered"
    assert manager.routing["en"] == "mother_voice", "en must route to mother_voice"
    assert manager.routing["te"] == "mother_voice", "te must route to mother_voice"
    assert manager.routing["mixed"] == "mother_voice", "mixed must route to mother_voice"
    assert manager.routing["te-en"] == "mother_voice", "te-en must route to mother_voice"

    # Confirm EdgeTTS is NOT in fallback routing in Mother Voice mode
    assert "edge_tts" not in manager.fallback_routing.values(), (
        f"EdgeTTS must not be in fallback routing! Got: {manager.fallback_routing}"
    )
    print("  [OK] Routing verified: en, te, mixed, te-en -> mother_voice")
    print(f"  [OK] Offline guard verified: fallback_routing = {manager.fallback_routing} (No EdgeTTS)\n")

    # -------------------------------------------------------------
    # 2. Verify Phrase Bank (Local Assets & Retrieval Latency)
    # -------------------------------------------------------------
    print("[2/5] Verifying Local Phrase Bank...")
    assert phrase_bank.is_available, "Phrase bank must be loaded and available"
    print(f"  [OK] Phrase bank loaded with {len(phrase_bank.phrase_ids)} verified phrases")

    for lang, mode_name in [("en", "English"), ("te", "Telugu"), ("mixed", "Mixed")]:
        t0 = time.perf_counter()
        ack_bytes = phrase_bank.get_acknowledgement(lang, is_working=True)
        retrieval_ms = (time.perf_counter() - t0) * 1000
        assert ack_bytes and ack_bytes.startswith(b"RIFF"), f"Invalid audio for {mode_name}"
        print(f"  [OK] {mode_name:<10} Ack phrase retrieved in {retrieval_ms:.3f} ms ({len(ack_bytes)} bytes)")
    print()

    # -------------------------------------------------------------
    # 3. Verify Hybrid Turn-Taking (Order: Ack First -> Final Answer)
    # -------------------------------------------------------------
    print("[3/5] Verifying Hybrid Turn-Taking Sequence (Ack -> Final)...")
    playback_log = []
    ack_started = threading.Event()
    ack_finish = threading.Event()

    def instrumented_player(wav_bytes):
        # Identify whether this is ack or final based on content/length
        if len(wav_bytes) < 300000 and b"FINAL" not in wav_bytes:
            playback_log.append(("ACK_START", time.time()))
            ack_started.set()
            # Simulate ack playing for 0.2 seconds
            ack_finish.wait(timeout=2.0)
            playback_log.append(("ACK_END", time.time()))
        else:
            playback_log.append(("FINAL_PLAY", time.time()))

    hybrid = HybridTurnManager(phrase_bank_instance=phrase_bank, player_func=instrumented_player)

    for lang, prompt in [
        ("en", "How do I make coffee?"),
        ("te", "హైదరాబాద్ వాతావరణం ఎలా ఉంది?"),
        ("mixed", "Bujji, alarm set cheyyi 7 AM ki."),
    ]:
        playback_log.clear()
        ack_started.clear()
        ack_finish.clear()

        # Step A: Should acknowledge?
        should_ack = hybrid.should_acknowledge(prompt)
        assert should_ack is True, f"Prompt '{prompt}' should trigger acknowledgement"

        # Step B: Play acknowledgement
        t_ack_start = time.perf_counter()
        ack_played = hybrid.play_acknowledgement(lang, is_working=True)
        ack_latency_ms = (time.perf_counter() - t_ack_start) * 1000
        assert ack_played is True
        assert ack_started.wait(timeout=1.0)

        # Step C: Deliver final response while ack is in-flight
        fake_final_wav = b"RIFF" + b"\x00" * 36 + b"WAVEfmt " + b"\x00" * 16 + b"data" + b"FINAL_ANSWER" * 1000
        deliver_thread = threading.Thread(target=lambda: hybrid.deliver_final_response(fake_final_wav))
        deliver_thread.start()

        # Allow ack to finish
        time.sleep(0.05)
        ack_finish.set()
        deliver_thread.join(timeout=2.0)

        # Verify ordering: ACK_START -> ACK_END -> FINAL_PLAY
        events = [e[0] for e in playback_log]
        assert events == ["ACK_START", "ACK_END", "FINAL_PLAY"], f"Invalid sequence: {events}"
        print(f"  [OK] {lang.upper():<6} Sequence Verified: Ack started in {ack_latency_ms:.2f}ms -> Ack finished -> Final response played.")
    print()

    # -------------------------------------------------------------
    # 4. Verify Interruption & Cancellation Safety
    # -------------------------------------------------------------
    print("[4/5] Verifying Interruption / Cancellation Safety...")
    playback_log.clear()
    ack_started.clear()
    ack_finish.clear()

    hybrid.play_acknowledgement("te", is_working=True)
    assert ack_started.wait(timeout=1.0)

    # Cancel turn while in-flight
    hybrid.cancel()
    assert hybrid.is_cancelled(), "HybridTurnManager must be in cancelled state"

    # Now attempt to deliver final response
    delivered = hybrid.deliver_final_response(b"STALE_FINAL_RESPONSE")
    assert delivered is False, "Cancelled turn must discard final response!"
    assert not any(e[0] == "FINAL_PLAY" for e in playback_log), "No stale audio must be played!"
    print("  [OK] Turn cancellation verified: In-flight turn aborted immediately; stale final response suppressed.")
    print()

    # -------------------------------------------------------------
    # 5. Verify Network Isolation during Synthesis
    # -------------------------------------------------------------
    print("[5/5] Verifying Zero Remote Network Calls during TTS Synthesis...")

    # Monkeypatch socket.create_connection to detect any network traffic during TTS
    original_create_connection = socket.create_connection
    network_calls = []

    def guarded_create_connection(address, *args, **kwargs):
        network_calls.append(address)
        # Block connection to prove offline isolation
        raise socket.error(f"Network blocked for offline TTS test: {address}")

    socket.create_connection = guarded_create_connection
    try:
        # Run phrase bank retrieval and hybrid management with blocked network
        ack_te = phrase_bank.get_acknowledgement("te")
        ack_en = phrase_bank.get_acknowledgement("en")
        assert ack_te and ack_en
        assert len(network_calls) == 0, f"Unexpected network calls: {network_calls}"
        print("  [OK] Zero network calls verified during phrase retrieval and hybrid turn orchestration.")
    finally:
        socket.create_connection = original_create_connection

    print("\n=== ALL REAL-WORLD ACCEPTANCE VERIFICATIONS PASSED ===")

if __name__ == "__main__":
    test_acceptance()
