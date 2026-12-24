"""
tests/test_agent_swarm.py -- Unit & Integration Tests for Bujji Multi-Agent Swarm (MAS).

Hardware and network boundaries (RSS/HTTP, LLM synthesis, Win32 cursor/keyboard) are mocked
so CI runs deterministically and quickly without live side effects.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from agents.companion_agent import CompanionAgent
from agents.coordinator import AgentCoordinator
from agents.laptop_control_agent import LaptopControlAgent
from agents.lifestyle_booking_agent import LifestyleBookingAgent
from agents.web_search_agent import WebSearchAgent

_FAKE_RSS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item><title>India announces new AI research mission - Example News</title></item>
  <item><title>Global chipmakers expand capacity - Tech Wire</title></item>
  <item><title>Monsoon forecast updated for southern states - Weather Desk</title></item>
</channel></rss>"""


def _mock_urlopen_rss(*_args, **_kwargs):
    resp = MagicMock()
    resp.read.return_value = _FAKE_RSS_XML
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


def test_companion_agent_hunger_and_affirmation():
    companion = CompanionAgent()
    conf = companion.can_handle("Bujji iam Hungry")
    assert conf >= 0.90

    res = companion.execute("Bujji iam Hungry")
    assert res.success is True
    assert "Biryani" in res.spoken_reply
    assert "Swiggy" in res.spoken_reply or "Zomato" in res.spoken_reply
    assert companion.pending_offer == "food_biryani"

    conf_yes = companion.can_handle("yes please")
    assert conf_yes >= 0.90
    res_yes = companion.execute("yes please")
    assert res_yes.success is True
    assert companion.pending_offer is None


def test_companion_agent_boredom_and_affirmation():
    companion = CompanionAgent()
    conf = companion.can_handle("iam boared")
    assert conf >= 0.90

    res = companion.execute("iam boared")
    assert res.success is True
    assert "BookMyShow" in res.spoken_reply
    assert "movie" in res.spoken_reply
    assert companion.pending_offer == "movie_bookmyshow"

    conf_yes = companion.can_handle("yes")
    assert conf_yes >= 0.90
    res_yes = companion.execute("yes")
    assert res_yes.success is True
    assert companion.pending_offer is None


def test_web_search_agent_current_affairs():
    web = WebSearchAgent()
    conf = web.can_handle("what are the current affairs today")
    assert conf >= 0.90

    with (
        patch("urllib.request.urlopen", side_effect=_mock_urlopen_rss),
        patch.object(web, "_synthesize_summary", return_value="Sir, today's top headline is India's new AI research mission."),
    ):
        res = web.execute("what are the current affairs today")
    assert res.success is True
    assert len(res.spoken_reply) > 20
    assert "Sir" in res.spoken_reply


def test_laptop_control_agent_open_and_type():
    control = LaptopControlAgent()
    conf = control.can_handle("open notepad and type hello world")
    assert conf >= 0.90

    with (
        patch("agents.laptop_control_agent.windows_agent.focus_window", return_value=True),
        patch("agents.laptop_control_agent.windows_agent.find_window", return_value={"hwnd": 1, "title": "Notepad"}),
        patch("agents.laptop_control_agent.windows_agent.type_text_anywhere", return_value=True),
        patch("agents.laptop_control_agent.time.sleep"),
        patch("actions.app_launcher.launch_app"),
    ):
        res = control.execute("open notepad and type hello world")
    assert res.success is True
    assert "notepad" in res.data["app"]
    assert "hello world" in res.data["text"]


def test_laptop_control_agent_cursor_and_mouse():
    control = LaptopControlAgent()
    conf_move = control.can_handle("move cursor to 500 500")
    assert conf_move >= 0.90

    with patch("agents.laptop_control_agent.windows_agent.move_cursor", return_value=True) as mock_move:
        res_move = control.execute("move cursor to 500 500")
    mock_move.assert_called_once_with(500, 500, smooth=True)
    assert res_move.success is True
    assert res_move.data["x"] == 500
    assert res_move.data["y"] == 500

    assert control.can_handle("click at 600 400") >= 0.90
    assert control.can_handle("double click") >= 0.90
    assert control.can_handle("scroll down") >= 0.90


def test_lifestyle_booking_agent():
    lifestyle = LifestyleBookingAgent()
    assert lifestyle.can_handle("book a movie on bookmyshow") >= 0.90
    assert lifestyle.can_handle("order food on swiggy") >= 0.90


def test_agent_coordinator_end_to_end():
    coord = AgentCoordinator()

    r1 = coord.route_and_execute("Bujji iam Hungry")
    assert r1 is not None
    assert r1.agent_name == "companion"
    assert "Biryani" in r1.spoken_reply

    with (
        patch("urllib.request.urlopen", side_effect=_mock_urlopen_rss),
        patch.object(coord.web_search, "_synthesize_summary", return_value="Sir, here are today's verified headlines."),
    ):
        r2 = coord.route_and_execute("what are the current affairs today")
    assert r2 is not None
    assert r2.agent_name == "web_search"
    assert len(r2.spoken_reply) > 20

    with patch("agents.laptop_control_agent.windows_agent.move_cursor", return_value=True):
        r3 = coord.route_and_execute("move cursor to 300 300")
    assert r3 is not None
    assert r3.agent_name == "laptop_control"
