import io
import json
import hashlib
import sys
from pathlib import Path
from unittest.mock import patch

_here = Path(__file__).resolve().parent
_backend = _here.parent
_repo = _backend.parent
for p in (str(_backend), str(_repo)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from tts.phrase_bank import PhraseBank


def test_phrase_bank_loads_manifest_and_verifies_hashes(tmp_path):
    # Create fake WAV file
    fake_wav = b"RIFF" + b"\x00" * 36 + b"WAVEfmt " + b"\x00" * 16 + b"data" + b"\x00" * 100
    sha = hashlib.sha256(fake_wav).hexdigest()
    wav_file = tmp_path / "te_ack_checking.wav"
    wav_file.write_bytes(fake_wav)

    manifest_data = {
        "project": "Test Phrase Bank",
        "phrases": [
            {
                "phrase_id": "te_ack_checking",
                "category": "working_status",
                "language": "te",
                "filename": "te_ack_checking.wav",
                "duration_seconds": 1.76,
                "sha256": sha,
            }
        ],
    }
    manifest_file = tmp_path / "phrase_manifest.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    bank = PhraseBank(phrase_dir=tmp_path, manifest_file=manifest_file, verify_hashes=True)
    assert bank.is_available
    assert "te_ack_checking" in bank.phrase_ids
    assert bank.get_phrase_bytes("te_ack_checking") == fake_wav


def test_phrase_bank_rejects_corrupted_hash(tmp_path):
    fake_wav = b"RIFFcorrupted_bytes"
    wav_file = tmp_path / "te_ack_checking.wav"
    wav_file.write_bytes(fake_wav)

    manifest_data = {
        "phrases": [
            {
                "phrase_id": "te_ack_checking",
                "category": "working_status",
                "language": "te",
                "filename": "te_ack_checking.wav",
                "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
            }
        ],
    }
    manifest_file = tmp_path / "phrase_manifest.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    bank = PhraseBank(phrase_dir=tmp_path, manifest_file=manifest_file, verify_hashes=True)
    assert not bank.is_available
    assert bank.get_phrase_bytes("te_ack_checking") is None


def test_phrase_bank_language_routing_and_fallbacks(tmp_path):
    def _create_phrase(pid, fname, lang):
        data = f"FAKE_AUDIO_{pid}".encode("utf-8")
        h = hashlib.sha256(data).hexdigest()
        (tmp_path / fname).write_bytes(data)
        return {
            "phrase_id": pid,
            "filename": fname,
            "language": lang,
            "sha256": h,
        }

    manifest_data = {
        "phrases": [
            _create_phrase("te_ack_checking", "te_check.wav", "te"),
            _create_phrase("te_ack_sure", "te_sure.wav", "te"),
            _create_phrase("en_ack_checking", "en_check.wav", "en"),
            _create_phrase("en_ack_sure", "en_sure.wav", "en"),
            _create_phrase("mixed_ack_checking", "mixed_check.wav", "te"),
            _create_phrase("mixed_ack_sure", "mixed_sure.wav", "te"),
            _create_phrase("te_repeat", "te_rep.wav", "te"),
            _create_phrase("en_repeat", "en_rep.wav", "en"),
        ]
    }
    manifest_file = tmp_path / "phrase_manifest.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    bank = PhraseBank(phrase_dir=tmp_path, manifest_file=manifest_file)
    assert bank.is_available

    # Telugu route
    assert bank.get_acknowledgement("te", is_working=True) == b"FAKE_AUDIO_te_ack_checking"
    assert bank.get_acknowledgement("te", is_working=False) == b"FAKE_AUDIO_te_ack_sure"
    assert bank.get_repeat_prompt("te") == b"FAKE_AUDIO_te_repeat"

    # English route
    assert bank.get_acknowledgement("en", is_working=True) == b"FAKE_AUDIO_en_ack_checking"
    assert bank.get_acknowledgement("en", is_working=False) == b"FAKE_AUDIO_en_ack_sure"
    assert bank.get_repeat_prompt("en") == b"FAKE_AUDIO_en_repeat"

    # Mixed route
    assert bank.get_acknowledgement("mixed", is_working=True) == b"FAKE_AUDIO_mixed_ack_checking"
    assert bank.get_acknowledgement("te-en", is_working=True) == b"FAKE_AUDIO_mixed_ack_checking"
    assert bank.get_acknowledgement("te-en", is_working=False) == b"FAKE_AUDIO_mixed_ack_sure"


def test_phrase_bank_contextual_greeting_response(tmp_path):
    def _create_phrase(pid, fname, lang, text):
        data = f"FAKE_AUDIO_{pid}".encode("utf-8")
        h = hashlib.sha256(data).hexdigest()
        (tmp_path / fname).write_bytes(data)
        return {
            "phrase_id": pid,
            "filename": fname,
            "language": lang,
            "text": text,
            "sha256": h,
        }

    manifest_data = {
        "phrases": [
            _create_phrase("en_greeting_howareyou", "en_greet.wav", "en", "Hello, how are you today? I hope you are doing well."),
            _create_phrase("te_greeting_today", "te_greet.wav", "te", "నమస్కారం, ఈ రోజు మీరు ఎలా ఉన్నారు?"),
        ]
    }
    manifest_file = tmp_path / "phrase_manifest.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    bank = PhraseBank(phrase_dir=tmp_path, manifest_file=manifest_file)
    assert bank.is_available

    # 1. English greeting query matches instant maternal audio
    en_match = bank.get_contextual_response("Hello, how are you today?", "en")
    assert en_match is not None
    reply_text, audio_bytes = en_match
    assert "Hello, how are you today?" in reply_text
    assert audio_bytes == b"FAKE_AUDIO_en_greeting_howareyou"

    # 2. Telugu greeting query matches instant maternal audio
    te_match = bank.get_contextual_response("నమస్కారం ఎలా ఉన్నారు?", "te")
    assert te_match is not None
    te_reply, te_audio = te_match
    assert "నమస్కారం" in te_reply
    assert te_audio == b"FAKE_AUDIO_te_greeting_today"

    # 3. Non-greeting command or dynamic query falls through (returns None)
    assert bank.get_contextual_response("Open Google Chrome", "en") is None
    assert bank.get_contextual_response("What is the weather in Hyderabad?", "en") is None
    assert bank.get_contextual_response("What is the time right now?", "en") is None
    assert bank.get_contextual_response("what time is it", "en") is None
    assert bank.get_contextual_response("what is today's date", "en") is None
    assert bank.get_contextual_response("set an alarm for 7 am", "en") is None
    assert bank.get_contextual_response("Hello, what time is it?", "en") is None


def test_phrase_bank_blocks_unsafe_t3_mtl_te_english_and_prefers_confirmed(tmp_path):
    """Ensure English/mixed t3_mtl_te clips (like the corrupted 'sharaaa ayee' asset) are blocked
    while clean non-t3_mtl_te confirmation clips ('en_confirmed' for Done vs 'en_ack_sure' for Sure) work."""
    def _write_phrase(pid, fname, lang, model):
        data = b"RIFF" + b"\x00" * 36 + b"WAVEfmt " + b"\x00" * 16 + b"data" + pid.encode("utf-8")
        (tmp_path / fname).write_bytes(data)
        return {
            "phrase_id": pid,
            "filename": fname,
            "language": lang,
            "sha256": hashlib.sha256(data).hexdigest(),
            "generation_settings": {"model": model},
        }, data

    p_unsafe, _ = _write_phrase("en_ack_sure", "en_sure_bad.wav", "en", "t3_mtl_te.safetensors")
    p_unsafe_mix, _ = _write_phrase("mixed_ack_checking", "mix_bad.wav", "te", "t3_mtl_te.safetensors")
    p_done, done_bytes = _write_phrase(
        "en_confirmed", "en_done.wav", "en", "tts_models/multilingual/multi-dataset/xtts_v2"
    )
    p_te_ok, te_bytes = _write_phrase("te_ack_sure", "te_sure.wav", "te", "edge_tts:te-IN-ShrutiNeural")

    manifest_file = tmp_path / "phrase_manifest.json"
    manifest_file.write_text(
        json.dumps({"phrases": [p_unsafe, p_unsafe_mix, p_done, p_te_ok]}),
        encoding="utf-8",
    )

    bank = PhraseBank(phrase_dir=tmp_path, manifest_file=manifest_file)
    assert bank.is_available
    # Corrupted t3_mtl_te English/mixed clips must never be served
    assert bank.get_acknowledgement("en", is_working=False) is None
    assert bank.get_acknowledgement("mixed", is_working=True) is None
    # "done" selects clean en_confirmed; even fallback from unsafe en_ack_sure reaches clean en_confirmed
    assert bank.get_confirmation("en", text="Done.") == done_bytes
    assert bank.get_confirmation("en", text="Sure.") == done_bytes
    assert bank.get_confirmation("te", text="సరే") == te_bytes


def test_hybrid_turn_manager_uses_en_ack_checking_for_working_en(tmp_path):
    """Working English acknowledgements must use en_ack_checking rather than falling back to en_ack_sure."""
    from tts.hybrid_turn_manager import HybridTurnManager

    played = []

    class StubBank:
        is_available = True

        def get_phrase_info(self, pid):
            return {"generation_settings": {"model": "t3_mtl_te.safetensors"}}

        def get_acknowledgement(self, language, is_working=True):
            return f"ACK:{language}:{is_working}".encode("utf-8")

    htm = HybridTurnManager(phrase_bank_instance=StubBank(), player_func=played.append)
    assert htm.play_acknowledgement("en", is_working=True) is True
    # Wait briefly for ack thread
    htm._ack_playback_done.wait(timeout=1.0)
    assert played == [b"ACK:en:True"]
