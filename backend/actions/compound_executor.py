"""
actions/compound_executor.py — Execute multiple OS actions from one command.

Handles: "open Chrome and YouTube", "launch Spotify and play music"
"""
from __future__ import annotations

import logging
import re
from typing import List

from actions.app_launcher import launch_app
from actions.browser_launcher import open_url
from actions.device_index import KNOWN_APPS, normalize
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.compound")

_KNOWN_URL_SITES = frozenset({
    "google", "youtube", "youtube music", "gmail", "github", "stackoverflow", "reddit",
    "twitter", "facebook", "instagram", "linkedin", "wikipedia", "netflix",
    "amazon", "flipkart", "maps",
})

_MEDIA_PLATFORM_TARGETS = frozenset({
    "youtube", "youtube music", "spotify",
})


def _clean_vocative(text: str) -> str:
    t = re.sub(r"^(?:hey\s+)?bujji\s*[,:]+\s*", "", text.strip(), flags=re.IGNORECASE)
    t = re.sub(r"(?:\s*,\s*bujji|\s+bujji)[.!?]*$", "", t, flags=re.IGNORECASE)
    return t.strip()


def split_compound_targets(text: str) -> List[str]:
    """Split 'chrome and youtube' or 'chrome, youtube' into individual targets."""
    cleaned = _clean_vocative(text)
    # Remove leading open/launch verb phrase
    cleaned = re.sub(
        r"^(?:open|launch|start|run|show|bring\s+up|can\s+you\s+open|please\s+open)\s+"
        r"(?:the\s+|my\s+|an?\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+(?:for\s+me|please|now)\s*$", "", cleaned, flags=re.IGNORECASE)
    parts = re.split(r"\s+and\s+|\s*,\s*|\s+then\s+", cleaned, flags=re.IGNORECASE)
    return [p.strip().rstrip(".") for p in parts if p.strip()]


def is_compound_command(text: str) -> bool:
    lower = _clean_vocative(text).lower()
    if re.search(r"\s+(?:and|then)\s+", lower) and re.match(
        r"^\s*(?:open|launch|start|run|can\s+you\s+open|please\s+open)\b", lower
    ):
        return True
    if "," in lower and re.match(r"^\s*(?:open|launch|start)\b", lower):
        return True
    return False


def _is_play_clause(target: str) -> bool:
    return bool(re.match(r"^(?:play|put\s+on)\b", target.strip(), re.I))


def _resolve_target(
    target: str,
    browser_hint: str | None = None,
    media_hint: str | None = None,
) -> ActionResult:
    """Open one target as app, music action, or URL."""
    t = target.strip()
    norm = normalize(t)

    # Music playback action in compound statement (e.g. "play a Telugu song")
    if _is_play_clause(t):
        from actions.music_player import play_music
        from intent.parser import parse_intent
        intent = parse_intent(t)
        kind = intent.extra.get("kind", "generic")
        movie = intent.extra.get("movie")
        explicit_app = intent.extra.get("app")
        if not explicit_app and "youtube music" in t.lower():
            explicit_app = "youtube music"
        elif not explicit_app and "youtube" in t.lower():
            explicit_app = "youtube"
        elif not explicit_app and "spotify" in t.lower():
            explicit_app = "spotify"
        target_app = explicit_app or media_hint or browser_hint
        return play_music(intent.target or "", preferred_app=target_app, kind=kind, movie=movie)

    # Known website → browser
    if norm in _KNOWN_URL_SITES or norm.replace(" ", "") in _KNOWN_URL_SITES:
        return open_url(t, browser=browser_hint)

    # Known app alias
    if norm in KNOWN_APPS or any(norm in k or k in norm for k in KNOWN_APPS):
        return launch_app(t)

    # "google chrome" style browser names → app
    if any(b in norm for b in ("chrome", "edge", "firefox", "brave", "opera")):
        return launch_app(t)

    # Default: try app first, then URL
    result = launch_app(t)
    if result.success:
        return result
    return open_url(t, browser=browser_hint)


def execute_compound(text: str) -> ActionResult:
    """
    Execute multiple open/launch targets from one utterance.
    Example:
      - "open Google Chrome and YouTube" -> opens Chrome, opens YouTube
      - "open YouTube and play a Telugu song" -> plays Telugu song on YouTube
    """
    raw_targets = split_compound_targets(text)
    if len(raw_targets) < 2:
        return ActionResult(
            success=False, action=ActionType.COMPOUND_OPEN,
            message="I couldn't parse multiple targets.",
        )

    # Extract browser hint: "open youtube in chrome"
    browser_hint = None
    m = re.search(r"\bin\s+(chrome|edge|firefox|brave|opera)\b", text, re.I)
    if m:
        browser_hint = m.group(1)

    cleaned_targets = [
        re.sub(r"\s+in\s+(?:chrome|edge|firefox|brave|opera)\s*$", "", tgt, flags=re.I).strip()
        for tgt in raw_targets
    ]
    cleaned_targets = [tgt for tgt in cleaned_targets if tgt]

    messages: List[str] = []
    all_ok = True
    media_hint: str | None = None
    idx = 0

    while idx < len(cleaned_targets):
        target = cleaned_targets[idx]
        norm = normalize(target)

        # If target is a media platform (e.g. "YouTube" or "Spotify") and the next clause
        # is a playback action (e.g. "play a Telugu song"), fold them into one direct play
        # on that platform instead of opening a blank homepage AND falling back to Spotify.
        if (
            norm in _MEDIA_PLATFORM_TARGETS
            and idx + 1 < len(cleaned_targets)
            and _is_play_clause(cleaned_targets[idx + 1])
        ):
            media_hint = norm
            idx += 1
            continue

        if norm in _MEDIA_PLATFORM_TARGETS:
            media_hint = norm

        r = _resolve_target(target, browser_hint=browser_hint, media_hint=media_hint)
        messages.append(r.message.rstrip("."))
        if not r.success:
            all_ok = False
        idx += 1

    combined = ". ".join(messages) + "." if messages else "Done."
    logger.info("CompoundExecutor: %d targets (media_hint=%s), success=%s", len(cleaned_targets), media_hint, all_ok)
    return ActionResult(
        success=all_ok,
        action=ActionType.COMPOUND_OPEN,
        message=combined,
        data={"targets": cleaned_targets, "media_hint": media_hint},
    )
