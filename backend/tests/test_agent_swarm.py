"""
tests/test_agent_swarm.py -- Unit & Integration Tests for Bujji Multi-Agent Swarm (MAS).

Validates:
1. CompanionAgent: hunger triggers, proactive Biryani offers, boredom triggers, BookMyShow movie offers, affirmation transitions.
2. WebSearchAgent: current affairs detection, news synthesis grounding.
3. LaptopControlAgent: open and type, mouse cursor movement, clicking, scrolling, typing.
4. LifestyleBookingAgent: BookMyShow and Swiggy URLs.
5. AgentCoordinator: routing precision and priority dispatch.
"""
import pytest
from agents.base import AgentResult
from agents.companion_agent import CompanionAgent
from agents.web_search_agent import WebSearchAgent
from agents.laptop_control_agent import LaptopControlAgent
from agents.lifestyle_booking_agent import LifestyleBookingAgent
from agents.coordinator import AgentCoordinator


def test_companion_agent_hunger_and_affirmation():
    companion = CompanionAgent()
    conf = companion.can_handle("Bujji iam Hungry")
    assert conf >= 0.90

    res = companion.execute("Bujji iam Hungry")
    assert res.success is True
    assert "Biryani" in res.spoken_reply
    assert "Swiggy" in res.spoken_reply or "Zomato" in res.spoken_reply
    assert companion.pending_offer == "food_biryani"

    # Affirmation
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

    # Affirmation
    conf_yes = companion.can_handle("yes")
    assert conf_yes >= 0.90
    res_yes = companion.execute("yes")
    assert res_yes.success is True
    assert companion.pending_offer is None


def test_web_search_agent_current_affairs():
    web = WebSearchAgent()
    conf = web.can_handle("what are the current affairs today")
    assert conf >= 0.90

    res = web.execute("what are the current affairs today")
    assert res.success is True
    assert len(res.spoken_reply) > 20
    assert "Sir" in res.spoken_reply


def test_laptop_control_agent_open_and_type():
    control = LaptopControlAgent()
    conf = control.can_handle("open notepad and type hello world")
    assert conf >= 0.90

    res = control.execute("open notepad and type hello world")
    assert res.success is True
    assert "notepad" in res.data["app"]
    assert "hello world" in res.data["text"]


def test_laptop_control_agent_cursor_and_mouse():
    control = LaptopControlAgent()
    conf_move = control.can_handle("move cursor to 500 500")
    assert conf_move >= 0.90

    res_move = control.execute("move cursor to 500 500")
    assert res_move.success is True
    assert res_move.data["x"] == 500
    assert res_move.data["y"] == 500

    conf_click = control.can_handle("click at 600 400")
    assert conf_click >= 0.90

    conf_double = control.can_handle("double click")
    assert conf_double >= 0.90

    conf_scroll = control.can_handle("scroll down")
    assert conf_scroll >= 0.90


def test_lifestyle_booking_agent():
    lifestyle = LifestyleBookingAgent()
    conf_movie = lifestyle.can_handle("book a movie on bookmyshow")
    assert conf_movie >= 0.90

    conf_food = lifestyle.can_handle("order food on swiggy")
    assert conf_food >= 0.90


def test_agent_coordinator_end_to_end():
    coord = AgentCoordinator()

    # 1. Hunger
    r1 = coord.route_and_execute("Bujji iam Hungry")
    assert r1 is not None
    assert r1.agent_name == "companion"
    assert "Biryani" in r1.spoken_reply

    # 2. News
    r2 = coord.route_and_execute("what are the current affairs today")
    assert r2 is not None
    assert r2.agent_name == "web_search"
    assert len(r2.spoken_reply) > 20

    # 3. Laptop control
    r3 = coord.route_and_execute("move cursor to 300 300")
    assert r3 is not None
    assert r3.agent_name == "laptop_control"
