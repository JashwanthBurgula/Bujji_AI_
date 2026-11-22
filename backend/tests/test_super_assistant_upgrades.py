"""
tests/test_super_assistant_upgrades.py -- Tests for:
1. Immediate Food Launch on Hunger ("iam hungry" -> opens Swiggy Biryani immediately)
2. Travel Concierge ("i want to travell to udaipur" -> opens MakeMyTrip & Google Flights)
3. Smart Query Distillation ("search about paradise movie and tell me the gross" -> distills clean keywords)
4. WhatsApp Contact Multi-Possibility Generator ("mamahia" -> generates all phonetic & cultural variants)
5. Experiential Mistake Learner (records and injects rules to prevent repeating past mistakes)
6. Universal Typing Anywhere ("type How are you" -> types anywhere, not just notes)
7. Semantic Visual Element Clicking ("click on Biriyani" -> visual/UIA grounding)
8. Search and Show On Screen ("search top rated Biriyani points and show it to me" -> opens browser to show)
"""
import pytest
from agents.coordinator import agent_coordinator
from agents.web_search_agent import distill_search_query
from calls.desktop_uia_driver import generate_contact_search_variants
from memory.mistake_learner import mistake_learner
from computer.windows_agent import windows_agent


def test_immediate_hunger_action(monkeypatch):
    """Bujji must immediately open Swiggy when user says 'iam hungry'."""
    launched_urls = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: launched_urls.append(url))

    res = agent_coordinator.route_and_execute("iam hungry")
    assert res is not None
    assert res.success is True
    assert "Swiggy" in res.spoken_reply
    assert "browser.open_swiggy" in res.actions_taken
    assert len(launched_urls) >= 1
    assert "swiggy.com" in launched_urls[0]


def test_travel_concierge_flow(monkeypatch):
    """Bujji must immediately open MakeMyTrip and Google Flights when user says travel to Udaipur."""
    launched_urls = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: launched_urls.append(url))

    res = agent_coordinator.route_and_execute("i want to travell to udaipur")
    assert res is not None
    assert res.success is True
    assert "Udaipur" in res.spoken_reply
    assert "MakeMyTrip" in res.spoken_reply
    assert "browser.open_google_flights" in res.actions_taken
    assert len(launched_urls) >= 2


def test_search_query_distillation():
    """Bujji must distill conversational multi-part questions into focused search keywords."""
    raw = "Bujji search about paradise movie and tell me what is the gross it made"
    distilled = distill_search_query(raw)
    assert "paradise movie" in distilled.lower()
    assert "gross" in distilled.lower()
    assert "and tell me" not in distilled.lower()
    assert "bujji" not in distilled.lower()


def test_contact_search_variants():
    """Bujji must generate all phonetic and cultural variants for 'mamahia'."""
    variants = generate_contact_search_variants("mamahia")
    lower_variants = [v.lower() for v in variants]
    assert "mamahia" in lower_variants
    assert "mamaya" in lower_variants
    assert "mama" in lower_variants
    assert "mavayya" in lower_variants


def test_mistake_learner_rules():
    """Mistake learner must match relevant rules and format them for prompt injection."""
    rules = mistake_learner.get_relevant_rules("i am hungry and need food")
    assert len(rules) >= 1
    assert any(r["category"] == "food_concierge" for r in rules)

    injection = mistake_learner.format_prompt_injection("i want to write a snake game in python")
    assert "CRITICAL EXPERIENTIAL RULES" in injection
    assert "pygame" in injection.lower() or "curses" in injection.lower()


def test_universal_typing_anywhere(monkeypatch):
    """Bujji must type anywhere on the screen regardless of length or application."""
    typed_strings = []
    monkeypatch.setattr(windows_agent, "type_text_anywhere", lambda txt: typed_strings.append(txt))

    res = agent_coordinator.route_and_execute("Bujji type How are you")
    assert res is not None
    assert res.success is True
    assert "os.type_text_anywhere" in res.actions_taken
    assert len(typed_strings) == 1
    assert typed_strings[0] == "How are you"


def test_semantic_visual_click_routing(monkeypatch):
    """Bujji must route 'click on Biriyani' to visual element grounding, not blind clicking."""
    from computer import vision_click
    monkeypatch.setattr(vision_click, "locate_and_act", lambda target, action: (True, (640, 480), f"Located and clicked '{target}' at (640, 480)."))

    res = agent_coordinator.route_and_execute("Bujji click on Biriyani")
    assert res is not None
    assert res.success is True
    assert "vision.click:Biriyani" in res.actions_taken
    assert "(640, 480)" in res.spoken_reply


def test_search_and_show_on_screen(monkeypatch):
    """When user asks to search and show results, Bujji must open the browser and show them."""
    opened_urls = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: opened_urls.append(url))

    res = agent_coordinator.route_and_execute("search top rated Biriyani points and show it to me")
    assert res is not None
    assert res.success is True
    assert "browser.show_results" in res.actions_taken
    assert len(opened_urls) >= 1
    assert "maps" in opened_urls[0] or "google.com" in opened_urls[0]
