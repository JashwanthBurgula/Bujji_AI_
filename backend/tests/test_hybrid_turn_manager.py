import sys
import time
import threading
from pathlib import Path
from unittest.mock import MagicMock

_here = Path(__file__).resolve().parent
_backend = _here.parent
_repo = _backend.parent
for p in (str(_backend), str(_repo)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from tts.hybrid_turn_manager import HybridTurnManager


def test_should_acknowledge_rules():
    mock_bank = MagicMock()
    mock_bank.is_available = True
    manager = HybridTurnManager(phrase_bank_instance=mock_bank)

    # Trivial / instant tools should NOT be acknowledged
    assert not manager.should_acknowledge("what time is it?", tool_name="time")
    assert not manager.should_acknowledge("stop", tool_name="stop")
    assert not manager.should_acknowledge("quiet", tool_name=None)
    assert not manager.should_acknowledge("volume up", tool_name="volume_up")

    # Confirmation turns should NOT play working filler
    assert not manager.should_acknowledge("yes", is_confirmation=True)

    # Non-trivial / conversational turns SHOULD be acknowledged
    assert manager.should_acknowledge("tell me a story", tool_name=None)
    assert manager.should_acknowledge("how is the weather in Hyderabad?", tool_name="weather")
    assert manager.should_acknowledge("నమస్కారం, ఈ రోజు ప్లాన్ ఏంటి?", tool_name=None)


def test_should_acknowledge_returns_false_if_phrase_bank_unavailable():
    mock_bank = MagicMock()
    mock_bank.is_available = False
    manager = HybridTurnManager(phrase_bank_instance=mock_bank)

    assert not manager.should_acknowledge("tell me a story", tool_name=None)


def test_play_acknowledgement_calls_player_non_blocking():
    mock_bank = MagicMock()
    mock_bank.is_available = True
    mock_bank.get_acknowledgement.return_value = b"FAKE_ACK_WAV"

    played_audio = []
    play_event = threading.Event()

    def fake_player(data):
        played_audio.append(data)
        play_event.set()

    manager = HybridTurnManager(phrase_bank_instance=mock_bank, player_func=fake_player)
    result = manager.play_acknowledgement(language="te", is_working=True)

    assert result is True
    assert play_event.wait(timeout=2.0)
    assert played_audio == [b"FAKE_ACK_WAV"]


def test_deliver_final_response_waits_for_ack_completion():
    mock_bank = MagicMock()
    mock_bank.is_available = True
    mock_bank.get_acknowledgement.return_value = b"FAKE_ACK_WAV"

    order = []
    ack_started = threading.Event()
    finish_ack = threading.Event()

    def fake_player(data):
        if data == b"FAKE_ACK_WAV":
            order.append("ack_start")
            ack_started.set()
            finish_ack.wait(timeout=2.0)
            order.append("ack_end")
        else:
            order.append("final_start")

    manager = HybridTurnManager(phrase_bank_instance=mock_bank, player_func=fake_player)

    # 1. Start ack
    manager.play_acknowledgement("en", is_working=True)
    assert ack_started.wait(timeout=2.0)

    # 2. In background, attempt deliver_final_response while ack is still playing
    def _deliver():
        manager.deliver_final_response(b"FINAL_WAV")

    t = threading.Thread(target=_deliver)
    t.start()

    # Verify final has not played yet because ack is in progress
    time.sleep(0.05)
    assert order == ["ack_start"]

    # 3. Finish ack
    finish_ack.set()
    t.join(timeout=2.0)

    assert order == ["ack_start", "ack_end", "final_start"]


def test_cancellation_discards_final_response():
    mock_bank = MagicMock()
    mock_bank.is_available = True
    mock_bank.get_acknowledgement.return_value = b"FAKE_ACK_WAV"

    played = []

    def fake_player(data):
        played.append(data)

    manager = HybridTurnManager(phrase_bank_instance=mock_bank, player_func=fake_player)

    # Cancel the turn
    manager.cancel()
    assert manager.is_cancelled()

    # Attempt to deliver final response after cancellation
    delivered = manager.deliver_final_response(b"FINAL_WAV")
    assert delivered is False
    assert b"FINAL_WAV" not in played


def test_hybrid_turn_manager_contextual_response_and_acknowledging_state():
    mock_bank = MagicMock()
    mock_bank.is_available = True
    mock_bank.get_contextual_response.return_value = ("Hello, how are you today?", b"WAV_GREETING")

    manager = HybridTurnManager(phrase_bank_instance=mock_bank)

    # 1. Contextual response returns expected tuple
    res = manager.get_contextual_response("Hello, how are you today?", "en")
    assert res == ("Hello, how are you today?", b"WAV_GREETING")

    # 2. Initially not acknowledging
    assert not manager.is_acknowledging()

    # 3. When ack starts playing, is_acknowledging is True
    finish_ack = threading.Event()
    def slow_player(data):
        finish_ack.wait(timeout=2.0)

    manager = HybridTurnManager(phrase_bank_instance=mock_bank, player_func=slow_player)
    mock_bank.get_acknowledgement.return_value = b"FAKE_ACK"
    manager.play_acknowledgement("en", is_working=True)
    time.sleep(0.02)
    assert manager.is_acknowledging()

    # 4. Once finished, is_acknowledging is False
    finish_ack.set()
    time.sleep(0.05)
    assert not manager.is_acknowledging()
