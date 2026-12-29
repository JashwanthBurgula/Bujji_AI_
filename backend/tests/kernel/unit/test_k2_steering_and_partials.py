"""K2 tests: streaming partials gate, stop/change/continue steering, recorder cancel, and Orb text input."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from orb_bridge import OrbBridge
from stt.silence_detector import CHUNK_SAMPLES, SilenceBasedRecorder
from voice.steering import PartialActionGate, SteeringAction, classify_steering, measure_stop_dispatch


def test_classify_steering_en_and_tenglish():
    assert classify_steering("stop").action == SteeringAction.STOP
    assert classify_steering("Bujji, aapu please").action == SteeringAction.STOP
    assert classify_steering("cancel that").action == SteeringAction.STOP
    assert classify_steering("hold on").action == SteeringAction.STOP

    assert classify_steering("continue").action == SteeringAction.CONTINUE
    assert classify_steering("Bujji resume").action == SteeringAction.CONTINUE
    assert classify_steering("keep going").action == SteeringAction.CONTINUE
    assert classify_steering("cheppu").action == SteeringAction.CONTINUE

    ch1 = classify_steering("change it to open Spotify")
    assert ch1.action == SteeringAction.CHANGE
    assert ch1.replacement_text == "open Spotify"

    ch2 = classify_steering("instead, tell me a joke")
    assert ch2.action == SteeringAction.CHANGE
    assert ch2.replacement_text == "tell me a joke"

    ch3 = classify_steering("Bujji, switch to dark mode")
    assert ch3.action == SteeringAction.CHANGE
    assert ch3.replacement_text == "dark mode"

    assert classify_steering("open YouTube and search music").action == SteeringAction.NONE


def test_partial_action_gate_never_allows_action_before_final():
    gate = PartialActionGate()
    gate.reset_turn(7)
    gate.record_partial("delete all", turn_id=7)
    assert gate.allow_action_for_partial("delete all") is False
    assert gate.allow_action_for_partial("open chrome") is False
    assert gate.partials_seen == 1
    assert gate.blocked_partial_actions == 2
    assert gate.last_partial == "delete all"

    final = gate.finalize("open Chrome")
    assert final == "open Chrome"
    assert gate.finals_accepted == 1
    assert gate.last_partial == ""


def test_measure_stop_dispatch_records_real_elapsed_ms():
    cancelled = {"flag": False}

    def _cancel():
        time.sleep(0.002)
        cancelled["flag"] = True

    ms = measure_stop_dispatch(_cancel)
    assert cancelled["flag"] is True
    assert ms >= 1.0


def test_silence_recorder_on_chunk_and_cancel_event():
    seen_chunks = []
    cancel_ev = threading.Event()
    captured_cb = {}

    class _FakeStream:
        def __init__(self, **kwargs):
            captured_cb["fn"] = kwargs["callback"]
            self._timer = None

        def __enter__(self):
            # Feed 2 speech-like frames after the recorder's 40ms open-transient drain
            def _push():
                fn = captured_cb["fn"]
                frame = np.full((CHUNK_SAMPLES, 1), 0.1, dtype=np.float32)
                fn(frame, CHUNK_SAMPLES, None, None)
                fn(frame, CHUNK_SAMPLES, None, None)

            self._timer = threading.Timer(0.08, _push)
            self._timer.daemon = True
            self._timer.start()
            return self

        def __exit__(self, *args):
            if self._timer is not None:
                self._timer.cancel()
            return False

    fake_vad = SimpleNamespace(analyse=lambda _f, _sr: SimpleNamespace(rms_db=-20.0, has_speech=True))
    recorder = SilenceBasedRecorder(vad=fake_vad)

    def _on_chunk(frame: np.ndarray, sr: int) -> None:
        seen_chunks.append((len(frame), sr))
        cancel_ev.set()

    with patch("stt.silence_detector.sd.InputStream", _FakeStream):
        out = recorder.record(no_speech_timeout_s=1.0, on_chunk=_on_chunk, cancel_event=cancel_ev)

    assert out is None
    assert len(seen_chunks) == 1
    assert seen_chunks[0] == (CHUNK_SAMPLES, 16000)


def test_runtime_handle_steering_stop_and_change(tmp_path: Path):
    from voice.metrics_store import TurnMetricsStore
    from voice.runtime import RealtimeVoiceRuntime

    rt = RealtimeVoiceRuntime(
        llm=None,
        synthesize_fn=lambda _t, _l: b"",
        play_fn=lambda _w, _e: None,
        metrics_store=TurnMetricsStore(db_path=str(tmp_path / "m.db")),
    )
    fake_tts = MagicMock()
    rt.tts_streamer = fake_tts
    rt.save_paused_context(task_text="old task", reply_text="old reply")
    stop_dec = rt.handle_steering("stop")
    assert stop_dec.action == SteeringAction.STOP
    assert stop_dec.stop_latency_ms is not None and stop_dec.stop_latency_ms >= 0.0
    fake_tts.stop.assert_called()
    assert rt.has_paused_context() is False

    chg = rt.handle_steering("actually search Hyderabad weather")
    assert chg.action == SteeringAction.CHANGE
    _, saved_task = rt.pop_paused_context()
    assert saved_task == "search Hyderabad weather"


def test_orb_bridge_accepts_valid_text_submit_and_rejects_bad(monkeypatch):
    monkeypatch.setenv("BUJJI_ORB_AUTH", "true")
    monkeypatch.setenv("BUJJI_ORB_TOKEN", "k2-tok")
    received = []
    bridge = OrbBridge(enabled=False)
    bridge.set_inbound_handler(received.append)

    bridge._handle_inbound_message(json.dumps({"type": "text.submit", "text": "  what time is it  "}))
    assert len(received) == 1
    assert received[0] == {
        "type": "text.submit",
        "text": "what time is it",
        "is_final": True,
        "origin": "orb_text",
    }

    # Empty or oversized rejected
    bridge._handle_inbound_message(json.dumps({"type": "text.submit", "text": "   "}))
    bridge._handle_inbound_message(json.dumps({"type": "text.submit", "text": "x" * 501}))
    assert len(received) == 1


def test_text_input_ui_security_headers():
    root = Path(__file__).resolve().parents[4] / "orb"
    html = (root / "text_input.html").read_text(encoding="utf-8")
    js = (root / "text_input.js").read_text(encoding="utf-8")
    assert "default-src 'none'" in html
    assert "innerHTML" not in js
    assert "maxlength=\"500\"" in html
