"""
backend/tests/test_phase_speed_first_audio.py -- Speed to First Audio test suite.

Covers:
  - Compound command splitter ('open X and tell/ask/what...' -> action + QA)
  - Question text is NEVER sent to app/browser launcher
  - Parallel compound execution combines action result + LLM reply in one turn
  - ReplyAudioCache LRU behavior, normalization, hit/miss stats, and engine key isolation
  - StreamingTTSPlayer hits ReplyAudioCache on repeated phrases
  - BUJJI_ENABLE_ACK_FILLER defaults to 0 (no 'wait a minute, looking into that' filler)
  - Default endpoint silence window is 0.60s
  - System prompt defaults to 2-3 crisp spoken sentences
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from llm.prompts import build_system_prompt
from stt.silence_detector import SilenceBasedRecorder
from tts.reply_cache import ReplyAudioCache
from tts.streamer import StreamingTTSPlayer
from voice.compound_splitter import split_compound_command

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.mark.parametrize(
    "text,expected_head,expected_tail",
    [
        ("open YouTube and tell me a joke", "open YouTube", "tell me a joke"),
        ("open Chrome and ask what is Python", "open Chrome", "what is Python"),
        (
            "launch Spotify, then give me five facts about Hyderabad",
            "launch Spotify",
            "give me five facts about Hyderabad",
        ),
        ("Bujji, open GitHub and explain git rebase", "Bujji, open GitHub", "explain git rebase"),
    ],
)
def test_split_compound_command_valid(text, expected_head, expected_tail):
    res = split_compound_command(text)
    assert res is not None
    assert res.action_text == expected_head
    assert res.question_text == expected_tail


@pytest.mark.parametrize(
    "text",
    [
        "tell me a joke",
        "open YouTube",
        "what time is it",
        "tell me five facts about Hyderabad",
        "",
    ],
)
def test_split_compound_command_non_compound(text):
    assert split_compound_command(text) is None


def test_reply_audio_cache_lru_and_engine_isolation():
    cache = ReplyAudioCache(max_entries=4, max_chars=80)
    assert cache.get("Opening YouTube.", language="en", engine="edge") is None
    cache.put("Opening YouTube.", b"WAV_EDGE", language="en", engine="edge")
    # Normalized case/whitespace hit
    assert cache.get("  opening   youtube. ", language="en", engine="edge") == b"WAV_EDGE"
    # Engine isolation: switching edge -> xtts MUST miss
    assert cache.get("Opening YouTube.", language="en", engine="xtts") is None

    # LRU eviction above max_entries=4
    for i in range(4):
        cache.put(f"phrase {i}", f"W{i}".encode(), language="en", engine="edge")
    assert cache.size == 4
    assert cache.get("Opening YouTube.", language="en", engine="edge") is None
    assert cache.hits >= 1 and cache.misses >= 2


def test_streaming_tts_player_uses_reply_cache():
    synth_calls = []
    played = []

    def _synth(text: str, _lang: str) -> bytes:
        synth_calls.append(text)
        return f"WAV:{text}".encode()

    cache = ReplyAudioCache(max_entries=16)
    player = StreamingTTSPlayer(
        synthesize_fn=_synth,
        play_fn=lambda wav, _ev: played.append(wav),
        reply_cache=cache,
        cache_engine_name="edge_tts",
    )
    try:
        player.speak_reply_streaming("Opening YouTube.", turn_id=1, task_id="t1", language="en")
        player.speak_reply_streaming("Opening YouTube.", turn_id=2, task_id="t2", language="en")
        assert synth_calls == ["Opening YouTube."], "Second identical reply should hit cache!"
        assert len(played) == 2
        assert cache.hits == 1
    finally:
        player.shutdown()


def test_ack_filler_defaults_off_and_compound_runs_parallel():
    import voice_loop

    routed_inputs = []
    llm_started = threading.Event()
    route_started = threading.Event()

    def _fake_route(txt: str):
        routed_inputs.append(txt)
        route_started.set()
        llm_started.wait(timeout=1.0)
        return ("action_engine", "Opening YouTube.")

    def _fake_llm(**kwargs):
        llm_started.set()
        route_started.wait(timeout=1.0)
        return "Why did Python live on land? Because it was above C-level!"

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = "open YouTube and tell me a joke"
    fake_res.language = "en"
    fake_res.confidence = 0.88
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_llm = MagicMock()
    fake_llm.generate.side_effect = _fake_llm
    spoken = []

    with patch.dict("os.environ", {"BUJJI_MOTHER_VOICE_ENABLED": "1"}, clear=False) as env, \
         patch.object(voice_loop.tool_router, "route", side_effect=_fake_route), \
         patch.object(voice_loop.hybrid_turn_manager, "play_acknowledgement") as mock_ack, \
         patch.object(voice_loop, "_synthesize_speech_responsive", side_effect=lambda *_a, **kw: (spoken.append(kw["text"]), b"WAV")[1]), \
         patch.object(voice_loop, "_deliver_audio"):
        env.pop("BUJJI_ENABLE_ACK_FILLER", None)
        t0 = time.perf_counter()
        ok = voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
            wake_mode=True,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert ok is True
    # Ack filler ("wait a minute, looking into that") MUST NOT fire by default
    mock_ack.assert_not_called()
    # Question text NEVER sent to tool_router / launcher
    assert routed_inputs == ["open YouTube"]
    # Both action and joke executed in parallel and combined in one reply
    assert elapsed_ms < 2500.0
    assert "Opening YouTube." in spoken[0]
    assert "C-level" in spoken[0]


def test_default_silence_endpoint_and_concise_prompt():
    rec = SilenceBasedRecorder()
    assert rec.silence_duration_s == pytest.approx(0.60, abs=0.01)

    run_py = (REPO_ROOT / "backend" / "run.py").read_text(encoding="utf-8")
    assert "default=0.60" in run_py

    env_ex = (REPO_ROOT / "backend" / ".env.example").read_text(encoding="utf-8")
    assert "BUJJI_ENABLE_ACK_FILLER=0" in env_ex

    prompt = build_system_prompt("Jashwanth")
    assert "2-3 crisp sentences" in prompt
