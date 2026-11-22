"""
intent/parser.py -- Rule-based intent parser for Bujji OS assistant.

Converts natural-language to ActionIntent. Never raises.
Falls back to ActionIntent(UNKNOWN) for anything unrecognised.
"""
from __future__ import annotations
import logging, re
from typing import Optional
from actions.models import ActionIntent, ActionType
from tools.schedule_tool import _parse_duration_seconds

logger = logging.getLogger("bujji.intent.parser")

try:
    from actions.compound_executor import is_compound_command
except Exception:  # pragma: no cover
    def is_compound_command(text: str) -> bool:  # type: ignore
        return False

_OPEN_CAMERA_RE = re.compile(
    r"\b(?:open|launch|start|show|turn\s+on)\s+(?:the\s+|my\s+)?camera\b", re.IGNORECASE)

_TIMER_STATUS_RE = re.compile(
    r"\b(?:how\s+(?:much\s+)?time(?:\s+is)?\s+(?:left|remaining)"
    r"|is\s+(?:my|the)\s+timer(?:\s+still)?\s+running"
    r"|timer\s+status|check\s+(?:my\s+)?timer)\b", re.IGNORECASE)

_CANCEL_TIMER_RE = re.compile(
    r"\b(?:cancel|stop|clear|end|remove)\s+(?:my\s+|the\s+)?timer\b", re.IGNORECASE)

_SET_TIMER_RE = re.compile(
    r"\b(?:set\s+(?:a\s+)?(?:\w+[-\s]?)?timer|timer\s+for|start\s+(?:a\s+)?timer)\b",
    re.IGNORECASE)

_LIST_ALARMS_RE = re.compile(
    r"\b(?:list|show|what|display)\s+(?:my\s+|all\s+)?alarms?\b", re.IGNORECASE)

_CANCEL_ALARM_RE = re.compile(
    r"\b(?:cancel|stop|clear|remove|delete)\s+"
    r"(?:all\s+|my\s+|the\s+)?(?:active\s+)?alarm"
    r"(?:s\b|\b)(?:\s+for\s+(?P<kw>.+))?",
    re.IGNORECASE,
)

_SET_ALARM_RE = re.compile(
    r"\b(?:set\s+(?:an?\s+)?alarm|wake\s+me\s+(?:up\s+)?(?:at)?"
    r"|alarm\s+(?:at|for|in|after|tomorrow))\b", re.IGNORECASE)

_OPEN_URL_RE = re.compile(
    r"\b(?:open|go\s+to|browse|visit|navigate\s+to)\s+"
    r"(?P<site>[\w\s./-]+?)(?:\s+in\s+(?P<browser>\w+))?\s*$", re.IGNORECASE)

# Greedy match: allow hyphens/dots/+ in app name (anti-gravity, notepad++, vs-code, etc.)
_OPEN_APP_RE = re.compile(
    r"\b(?:open|launch|start|run|show|bring\s+up"
    r"|can\s+you\s+open|please\s+open)\s+"
    r"(?:the\s+|my\s+|an?\s+)?"
    r"(?P<app>(?!camera\b|website\b|url\b|link\b|browser\b)[\w][\w\s\-\.\+]*)"
    r"(?:\s+app(?:lication)?)?$",
    re.IGNORECASE,
)

# Sites known to be websites — "open youtube" → OPEN_URL
# NOTE: claude/chatgpt/gemini intentionally REMOVED — "open claude" means the app
_KNOWN_SITES = frozenset({
    "google", "youtube", "gmail", "github", "stackoverflow", "reddit", "twitter",
    "facebook", "instagram", "linkedin", "wikipedia", "netflix", "amazon", "flipkart",
    "maps", "whatsapp web", "spotify web", "perplexity",
})
_URL_RE = re.compile(
    r"https?://\S+|www\.\S+|\S+\.(?:com|org|net|io|dev|in|co|gov|edu)\S*",
    re.IGNORECASE)

_READ_NOTIF_RE = re.compile(
    r"\b(?:tell\s+me\s+(?:my\s+|the\s+)?notifications?"
    r"|read\s+(?:my\s+|the\s+)?notifications?"
    r"|what\s+notifications?"
    r"|any\s+notifications?"
    r"|check\s+(?:my\s+)?notifications?"
    r"|notification(?:s)?\s+(?:i\s+(?:got|have|received)|for\s+me)"
    r"|do\s+i\s+have\s+(?:any\s+)?notifications?)\b",
    re.IGNORECASE)

_ANSWER_CALL_RE = re.compile(
    r"\b(?:answer|pick\s+up|attend|take|accept)\s+(?:the\s+|my\s+|this\s+)?(?:phone\s+)?call\b"
    r"|\bpick\s+up\s+(?:the\s+)?phone\b",
    re.IGNORECASE)

_DECLINE_CALL_RE = re.compile(
    r"\b(?:decline|reject|ignore|hang\s+up|end)\s+(?:the\s+|my\s+|this\s+)?(?:phone\s+)?call\b",
    re.IGNORECASE)

_SPEAK_CALL_RE = re.compile(
    r"\b(?:speak\s+on\s+(?:my\s+)?behalf"
    r"|tell\s+them\s+(?:that\s+)?"
    r"|say\s+(?:on\s+(?:the\s+)?call\s+)?(?:that\s+)?"
    r"|answer\s+(?:the\s+call\s+)?and\s+(?:say|tell))\s*"
    r"(?P<msg>.+)?$",
    re.IGNORECASE)

_PAUSE_MUSIC_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|bujji[, ]+)?(?:pause|pause\s+it|pause\s+this|pause\s+music|stop\s+music|pause\s+song|pause\s+track)\s*$"
    r"|\b(?:pause|stop)\s+(?:the\s+)?(?:music|song|track|playback|media)\b|\bpause\s+playback\b",
    re.IGNORECASE)

_RESUME_MUSIC_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|bujji[, ]+)?(?:play|resume|unpause|play\s+it|play\s+this|resume\s+it|resume\s+music|resume\s+playback|unpause\s+music|continue\s+playback|continue\s+playing)\s*$",
    re.IGNORECASE)

_QUERY_ON_APP_RE = re.compile(
    r"^(?:search\s+|find\s+|look\s+up\s+)?(?P<query>.+?)\s+(?:on|in)\s+(?P<app>youtube(?:\s+music)?|spotify)\s*$",
    re.IGNORECASE,
)

_NEXT_TRACK_RE = re.compile(
    r"\b(?:next\s+(?:song|track)|skip\s+(?:this\s+)?(?:song|track)|skip\s+it)\b",
    re.IGNORECASE)

_PREV_TRACK_RE = re.compile(
    r"\b(?:previous\s+(?:song|track)|go\s+back\s+(?:a\s+)?(?:song|track)|last\s+song)\b",
    re.IGNORECASE)

_PLAY_ON_APP_RE = re.compile(
    r"\b(?:play|put\s+on)\s+(?:me\s+|the\s+song\s+|the\s+track\s+|a\s+video\s+|video\s+|a\s+short\s+|short\s+|shorts\s+)?"
    r"(?P<query>.+?)\s+(?:on|in)\s+(?P<app>spotify|youtube(?:\s+music)?|vlc|groove|itunes|apple\s+music)\s*$",
    re.IGNORECASE)

_PLAY_SOUNDTRACK_RE = re.compile(
    r"\b(?:play|put\s+on)\s+(?:(?:a|the|some)\s+)?"
    r"(?:song|songs|music|track|tracks|soundtrack|ost|video|videos)\s+"
    r"(?:from|of)\s+(?:the\s+)?(?:movie\s+|film\s+)?"
    r"(?P<movie>.+?)"
    r"(?:\s+(?:on|in)\s+(?P<app>spotify|youtube(?:\s+music)?|vlc|groove))?"
    r"\s*$",
    re.IGNORECASE,
)

_PLAY_GENERIC_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|bujji[, ]+)?"
    r"(?:play|put\s+on)\s+"
    r"(?:me\s+)?"
    r"(?:some\s+|a\s+|the\s+)?"
    r"(?:music|songs?|tunes?|videos?|shorts?|something(?:\s+to\s+listen\s+to)?|today'?s\s+top\s+hits)"
    r"(?:\s+(?:on|in)\s+(?P<app>spotify|youtube(?:\s+music)?|vlc|groove))?"
    r"(?:\s+(?:for\s+me|please|now))?"
    r"\s*$",
    re.IGNORECASE,
)

_CHATGPT_TOKEN = r"(?:chat\s*gpt|chatgpt|chagivity|chat\s*gvt|chatsypt|chat\s*gbt|chad\s*gpt|charge\s*pt|chargept|chat\s*jpt)"
_CHATGPT_SEARCH_RE = re.compile(
    rf"\b(?:search|ask|query|find|look\s+up)\s+(?:on\s+|in\s+)?{_CHATGPT_TOKEN}\s+(?:for|about|to|on)?\s*(?P<query>.+)$"
    rf"|\b(?:search|ask|query|find|look\s+up)\s+(?P<query2>.+?)\s+(?:on|in|with)\s+{_CHATGPT_TOKEN}\b"
    rf"|\b(?:open\s+)?{_CHATGPT_TOKEN}\s+(?:and\s+)?(?:type|search|ask|prompt)\s+(?:for\s+)?(?P<query3>.+)$",
    re.IGNORECASE,
)

_AI_SITE_TOKEN = r"(?P<site>claude\s+ai|claude|gemini|perplexity|github)"
_AI_SITE_TOKEN2 = r"(?P<site2>claude\s+ai|claude|gemini|perplexity|github)"
_AI_SITE_TOKEN3 = r"(?P<site3>claude\s+ai|claude|gemini|perplexity|github)"
_AI_SITE_SEARCH_RE = re.compile(
    rf"\b(?:search|ask|query|find|look\s+up)\s+(?:on\s+|in\s+)?{_AI_SITE_TOKEN}\s+(?:for|about|to|on)?\s*(?P<query>.+)$"
    rf"|\b(?:search|ask|query|find|look\s+up)\s+(?P<query2>.+?)\s+(?:on|in|with)\s+{_AI_SITE_TOKEN2}\b"
    rf"|\b(?:open\s+)?{_AI_SITE_TOKEN3}\s+(?:and\s+)?(?:type|search|ask|prompt)\s+(?:for\s+)?(?P<query3>.+)$",
    re.IGNORECASE,
)

_PLAY_SONG_RE = re.compile(
    r"\b(?:play|put\s+on)\s+(?:me\s+|the\s+song\s+|the\s+track\s+|song\s+)?"
    r"(?P<query>.+)$",
    re.IGNORECASE)

_SCREENSHOT_RE = re.compile(
    r"\b(?:take\s+(?:a\s+)?screenshot|screenshot|capture\s+(?:the\s+)?screen)\b",
    re.IGNORECASE)

_LOCK_RE = re.compile(
    r"\b(?:lock\s+(?:the\s+)?(?:screen|pc|computer|laptop|device)|lock\s+windows)\b",
    re.IGNORECASE)

_UNMUTE_RE = re.compile(
    r"\bunmute(?:\s+(?:the\s+)?(?:audio|sound|volume|mic|microphone))?\b",
    re.IGNORECASE)

_MUTE_RE = re.compile(
    r"\b(?:mute(?:\s+(?:the\s+)?(?:audio|sound|volume))?|silence\s+(?:the\s+)?(?:audio|sound))\b",
    re.IGNORECASE)

_VOL_UP_RE = re.compile(
    r"\b(?:volume\s+up|turn\s+(?:the\s+)?(?:volume|sound)\s+up|louder)\b",
    re.IGNORECASE)

_VOL_DOWN_RE = re.compile(
    r"\b(?:volume\s+down|turn\s+(?:the\s+)?(?:volume|sound)\s+down|quieter)\b",
    re.IGNORECASE)

_MINIMIZE_ALL_RE = re.compile(
    r"\b(?:minimize\s+all(?:\s+windows|\s+apps)?|show\s+(?:the\s+)?desktop|hide\s+all\s+windows)\b",
    re.IGNORECASE)

_MINIMIZE_RE = re.compile(
    r"\bminimize\s+(?:this|the|current)?\s*(?:window|app|screen)\b",
    re.IGNORECASE)

_MAXIMIZE_RE = re.compile(
    r"\b(?:maximize|full\s*screen)\s+(?:this|the|current)?\s*(?:window|app|screen)\b",
    re.IGNORECASE)

_CLOSE_WINDOW_RE = re.compile(
    r"\bclose\s+(?:this|the\s+current)\s+window\b",
    re.IGNORECASE)

_SWITCH_TO_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+)?switch\s+to\s+(?P<target>[\w\s\.\+\-]+?)(?:\s+(?:app|window))?\s*$",
    re.IGNORECASE)

_SWITCH_WINDOW_RE = re.compile(
    r"\b(?:switch\s+(?:window|windows|app|apps)|next\s+window|alt\s+tab)\b",
    re.IGNORECASE)

_SCROLL_RE = re.compile(
    r"\bscroll\s+(?:to\s+(?:the\s+)?)?(?P<dir>up|down|top|bottom)\b",
    re.IGNORECASE)

_BRIGHTNESS_SET_RE = re.compile(
    r"\bset\s+(?:the\s+)?(?:screen\s+)?brightness\s+(?:to\s+)?(?P<pct>\d{1,3})\s*%?\b",
    re.IGNORECASE)

_BRIGHTNESS_UP_RE = re.compile(
    r"\b(?:(?:increase|turn\s+up|raise|boost)\s+(?:the\s+)?(?:screen\s+)?brightness|brightness\s+up)\b",
    re.IGNORECASE)

_BRIGHTNESS_DOWN_RE = re.compile(
    r"\b(?:(?:decrease|turn\s+down|lower|dim)\s+(?:the\s+)?(?:screen\s+)?brightness|brightness\s+down)\b",
    re.IGNORECASE)

_BROWSER_NAV_RE = re.compile(
    r"\b(?:(?P<new_tab>open\s+(?:a\s+)?new\s+tab|new\s+tab)"
    r"|(?P<close_tab>close\s+(?:this\s+|the\s+)?tab)"
    r"|(?P<next_tab>next\s+tab)"
    r"|(?P<previous_tab>previous\s+tab)"
    r"|(?P<refresh>(?:refresh|reload)\s+(?:the\s+|this\s+)?page)"
    r"|(?P<go_back>go\s+back(?:\s+a\s+page)?)"
    r"|(?P<enter>press\s+enter)"
    r"|(?P<escape>press\s+esc(?:ape)?))\b",
    re.IGNORECASE)

_TYPE_TEXT_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+)?(?:type|dictate|enter\s+text)\s+(?P<text>.+)$",
    re.IGNORECASE)

_SEARCH_YOUTUBE_RE = re.compile(
    r"^(?:can\s+you\s+|please\s+)?(?:search\s+(?:on\s+)?youtube\s+(?:for\s+)?|youtube\s+search\s+(?:for\s+)?|"
    r"find\s+(?:on\s+)?youtube\s+(?:for\s+)?)(?P<query>.+?)$",
    re.IGNORECASE,
)

_CLOSE_APP_RE = re.compile(
    r"^(?:can\s+you\s+|please\s+)?(?:close|quit|exit|terminate|stop)\s+(?:the\s+|my\s+)?"
    r"(?P<app>[\w\s\.\+\-]+?)(?:\s+(?:app|window|now|please))?$",
    re.IGNORECASE,
)

_SEARCH_WEB_RE = re.compile(
    r"\b(?:search\s+(?:the\s+web\s+)?(?:for\s+)?|google\s+for\s+|look\s+up)\s+"
    r"(?P<query>.+)$",
    re.IGNORECASE)

_PLAY_BLOCKLIST = re.compile(
    r"\b(?:play\s+(?:a\s+)?(?:game|role)|play\s+along)\b",
    re.IGNORECASE)


def _strip_wake_vocative(text: str) -> str:
    """
    Remove conversational wake-word vocatives from command utterances:
      'Bujji, open YouTube' -> 'open YouTube'
      'Play some music, Bujji' -> 'Play some music'
    Preserves queries where 'Bujji' is the grammatical subject/object (e.g. 'who is Bujji').
    """
    cleaned = text.strip()
    cleaned = re.sub(r"^(?:hey\s+)?bujji\s*[,:]+\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:\s*,\s*bujji|\s+bujji)[.!?]*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or text.strip()


def parse_intent(text: str) -> ActionIntent:
    """Parse natural-language text to ActionIntent. Never raises."""
    try:
        from brain.wake_normalizer import canonicalize_asr_text
        cleaned = canonicalize_asr_text(text.strip())
        return _parse(_strip_wake_vocative(cleaned))
    except Exception as e:
        logger.error("IntentParser crashed: %s", e, exc_info=True)
        return ActionIntent()


def _parse(text: str) -> ActionIntent:
    if is_compound_command(text):
        return ActionIntent(intent=ActionType.COMPOUND_OPEN, extra={"utterance": text})

    if _OPEN_CAMERA_RE.search(text):
        return ActionIntent(intent=ActionType.OPEN_CAMERA)

    if _READ_NOTIF_RE.search(text):
        return ActionIntent(intent=ActionType.READ_NOTIFICATIONS)

    if _DECLINE_CALL_RE.search(text):
        return ActionIntent(intent=ActionType.DECLINE_CALL)

    if _SPEAK_CALL_RE.search(text) and re.search(
        r"\b(?:behalf|tell\s+them|say\s+on\s+(?:the\s+)?call|answer\s+and\s+(?:say|tell))\b",
        text, re.I,
    ):
        m = _SPEAK_CALL_RE.search(text)
        msg = (m.group("msg") or "").strip() if m else ""
        msg = re.sub(r"^(?:that\s+|them\s+)", "", msg, flags=re.I).strip()
        return ActionIntent(intent=ActionType.SPEAK_ON_CALL, extra={"message": msg})

    if _ANSWER_CALL_RE.search(text):
        return ActionIntent(intent=ActionType.ANSWER_CALL)

    if _PAUSE_MUSIC_RE.search(text):
        return ActionIntent(intent=ActionType.PAUSE_MUSIC)

    if _RESUME_MUSIC_RE.match(text):
        return ActionIntent(intent=ActionType.RESUME_MUSIC)

    if _NEXT_TRACK_RE.search(text):
        return ActionIntent(intent=ActionType.NEXT_TRACK)

    if _PREV_TRACK_RE.search(text):
        return ActionIntent(intent=ActionType.PREVIOUS_TRACK)

    # Check ChatGPT search requests
    m_gpt = _CHATGPT_SEARCH_RE.search(text)
    if m_gpt:
        q_gpt = (m_gpt.group("query") or m_gpt.group("query2") or m_gpt.group("query3") or "").strip()
        q_gpt = re.sub(r"^(?:for|about|to|on)\s+", "", q_gpt, flags=re.I).strip()
        logger.info("[CHATGPT] intent=SEARCH_CHATGPT query=%r", q_gpt)
        return ActionIntent(
            intent=ActionType.SEARCH_CHATGPT,
            target=q_gpt,
            extra={"app": "chatgpt", "query": q_gpt},
        )

    # Check Claude / Gemini / Perplexity / GitHub search requests
    m_site = _AI_SITE_SEARCH_RE.search(text)
    if m_site:
        site_name = (m_site.group("site") or m_site.group("site2") or m_site.group("site3") or "").strip().lower()
        q_site = (m_site.group("query") or m_site.group("query2") or m_site.group("query3") or "").strip()
        q_site = re.sub(r"^(?:for|about|to|on)\s+", "", q_site, flags=re.I).strip()
        if site_name and q_site:
            return ActionIntent(
                intent=ActionType.OPEN_URL,
                target=site_name,
                extra={"site_search": site_name, "query": q_site},
            )

    if not _PLAY_BLOCKLIST.search(text):
        # 1. Check generic play first (e.g. "play some music on YouTube")
        m_gen = _PLAY_GENERIC_RE.match(text.strip())
        if m_gen:
            app_gen = m_gen.group("app") if m_gen.lastindex else None
            try:
                app_gen = m_gen.group("app")
            except IndexError:
                app_gen = None
            logger.info("[MUSIC] intent=PLAY_MUSIC generic app=%r", app_gen)
            return ActionIntent(
                intent=ActionType.PLAY_MUSIC,
                target="music",
                extra={"kind": "generic", "app": app_gen, "title": "music"},
            )

        m = _PLAY_SOUNDTRACK_RE.search(text)
        if m:
            movie = m.group("movie").strip().rstrip(".")
            movie = re.sub(r"\s+(?:for\s+me|please|now)\s*$", "", movie, flags=re.I)
            movie = re.sub(r"^(?:the\s+)?(?:movie|film)\s+", "", movie, flags=re.I).strip()
            movie = re.sub(r"\s+(?:movie|film)\s*$", "", movie, flags=re.I).strip()
            app = m.group("app")
            if not movie or re.match(r"^(?:a|the)?\s*movies?$", movie, re.I):
                logger.info("[MUSIC] intent=PLAY_SOUNDTRACK movie=UNKNOWN raw=%r", text)
                return ActionIntent(
                    intent=ActionType.PLAY_SOUNDTRACK,
                    target=None,
                    extra={"kind": "soundtrack", "movie": None, "app": app, "title": None},
                )
            logger.info("[MUSIC] intent=PLAY_SOUNDTRACK movie=%r app=%r raw=%r", movie, app, text)
            return ActionIntent(
                intent=ActionType.PLAY_SOUNDTRACK,
                target=movie,
                extra={"kind": "soundtrack", "movie": movie, "app": app, "title": None},
            )
        m = _PLAY_ON_APP_RE.search(text)
        if m:
            query = m.group("query").strip()
            app_matched = m.group("app")
            # If query is generic ("some music", "a video", "a short", etc.)
            clean_q = re.sub(r"^(?:some|a|the)\s+", "", query, flags=re.I).strip().lower()
            if clean_q in ("music", "song", "songs", "video", "videos", "short", "shorts", "something"):
                logger.info("[MUSIC] intent=PLAY_MUSIC generic app=%r query=%r", app_matched, query)
                return ActionIntent(
                    intent=ActionType.PLAY_MUSIC,
                    target=query,
                    extra={"kind": "generic", "app": app_matched, "title": query},
                )
            if re.search(r"\b(?:song|songs|music|soundtrack)\s+from\b", query, re.I):
                pass
            else:
                logger.info("[MUSIC] intent=PLAY_TRACK title=%r app=%r", query, app_matched)
                return ActionIntent(
                    intent=ActionType.PLAY_TRACK,
                    target=query,
                    extra={"kind": "track", "title": query, "app": app_matched},
                )
        m = _PLAY_GENERIC_RE.match(text.strip())
        if m:
            app = m.group("app") if m.lastindex else None
            try:
                app = m.group("app")
            except IndexError:
                app = None
            logger.info("[MUSIC] intent=PLAY_MUSIC generic app=%r", app)
            return ActionIntent(
                intent=ActionType.PLAY_MUSIC,
                target="music",
                extra={"kind": "generic", "app": app},
            )
        m = _PLAY_SONG_RE.search(text)
        if m:
            query = m.group("query").strip().rstrip(".")
            query = re.sub(r"\s+(?:for\s+me|please|now)\s*$", "", query, flags=re.I)
            if query:
                logger.info("[MUSIC] intent=PLAY_TRACK title=%r", query)
                return ActionIntent(
                    intent=ActionType.PLAY_TRACK,
                    target=query,
                    extra={"kind": "track", "title": query},
                )

    m_app = _QUERY_ON_APP_RE.match(text)
    if m_app:
        q_app = m_app.group("query").strip().rstrip(".")
        app_name = m_app.group("app").strip().lower()
        if q_app and not q_app.lower().startswith(("open ", "launch ", "start ", "go to ")):
            logger.info("[MUSIC] intent=PLAY_TRACK inferred from app query=%r app=%r", q_app, app_name)
            return ActionIntent(
                intent=ActionType.PLAY_TRACK,
                target=q_app,
                extra={"kind": "track", "title": q_app, "app": app_name},
            )

    if _SCREENSHOT_RE.search(text):
        return ActionIntent(intent=ActionType.TAKE_SCREENSHOT)

    if _LOCK_RE.search(text):
        return ActionIntent(intent=ActionType.LOCK_SCREEN)

    if _UNMUTE_RE.search(text):
        return ActionIntent(intent=ActionType.UNMUTE_AUDIO)

    if _MUTE_RE.search(text):
        return ActionIntent(intent=ActionType.MUTE_AUDIO)

    if _VOL_UP_RE.search(text):
        return ActionIntent(intent=ActionType.CHANGE_VOLUME, extra={"direction": "up"})

    if _VOL_DOWN_RE.search(text):
        return ActionIntent(intent=ActionType.CHANGE_VOLUME, extra={"direction": "down"})

    m_bright_set = _BRIGHTNESS_SET_RE.search(text)
    if m_bright_set:
        return ActionIntent(intent=ActionType.BRIGHTNESS, extra={"level": int(m_bright_set.group("pct"))})

    if _BRIGHTNESS_UP_RE.search(text):
        return ActionIntent(intent=ActionType.BRIGHTNESS, extra={"direction": "up"})

    if _BRIGHTNESS_DOWN_RE.search(text):
        return ActionIntent(intent=ActionType.BRIGHTNESS, extra={"direction": "down"})

    if _MINIMIZE_ALL_RE.search(text):
        return ActionIntent(intent=ActionType.WINDOW_CONTROL, extra={"command": "minimize_all"})

    if _MINIMIZE_RE.search(text):
        return ActionIntent(intent=ActionType.WINDOW_CONTROL, extra={"command": "minimize"})

    if _MAXIMIZE_RE.search(text):
        return ActionIntent(intent=ActionType.WINDOW_CONTROL, extra={"command": "maximize"})

    if _CLOSE_WINDOW_RE.search(text):
        return ActionIntent(intent=ActionType.WINDOW_CONTROL, extra={"command": "close"})

    m_sw_to = _SWITCH_TO_RE.match(text.strip())
    if m_sw_to:
        tgt = m_sw_to.group("target").strip().rstrip(".")
        if tgt and tgt.lower() not in ("window", "windows", "app", "apps"):
            return ActionIntent(intent=ActionType.WINDOW_CONTROL, target=tgt, extra={"command": "focus"})

    if _SWITCH_WINDOW_RE.search(text):
        return ActionIntent(intent=ActionType.WINDOW_CONTROL, extra={"command": "switch"})

    m_scroll = _SCROLL_RE.search(text)
    if m_scroll:
        return ActionIntent(intent=ActionType.SCROLL, extra={"direction": m_scroll.group("dir").lower()})

    m_nav = _BROWSER_NAV_RE.search(text)
    if m_nav:
        for nav_cmd in ("new_tab", "close_tab", "next_tab", "previous_tab", "refresh", "go_back", "enter", "escape"):
            if m_nav.group(nav_cmd):
                return ActionIntent(intent=ActionType.BROWSER_NAV, extra={"command": nav_cmd})

    m_type = _TYPE_TEXT_RE.match(text.strip())
    if m_type:
        typed = m_type.group("text").strip()
        if typed:
            return ActionIntent(intent=ActionType.TYPE_TEXT, target=typed)

    m_yt = _SEARCH_YOUTUBE_RE.search(text)
    if m_yt:
        q_yt = m_yt.group("query").strip().rstrip(".")
        if q_yt:
            return ActionIntent(intent=ActionType.SEARCH_YOUTUBE, target=q_yt)

    m = _SEARCH_WEB_RE.search(text)
    if m:
        return ActionIntent(intent=ActionType.SEARCH_WEB, target=m.group("query").strip())

    m_close = _CLOSE_APP_RE.match(text.strip())
    if m_close:
        app_c = m_close.group("app").strip().rstrip(".")
        if app_c and app_c.lower() not in ("it", "this", "that", "timer", "alarm", "music", "song", "call"):
            return ActionIntent(intent=ActionType.CLOSE_APP, target=app_c)

    if _TIMER_STATUS_RE.search(text):
        return ActionIntent(intent=ActionType.GET_TIMER_STATUS)

    if _CANCEL_TIMER_RE.search(text):
        return ActionIntent(intent=ActionType.CANCEL_TIMER)

    if _SET_TIMER_RE.search(text):
        secs = _parse_duration_seconds(text)
        return ActionIntent(intent=ActionType.SET_TIMER, duration_seconds=secs)

    if _LIST_ALARMS_RE.search(text):
        return ActionIntent(intent=ActionType.LIST_ALARMS)

    m = _CANCEL_ALARM_RE.search(text)
    if m:
        return ActionIntent(intent=ActionType.CANCEL_ALARM, target=m.group("kw"))

    if _SET_ALARM_RE.search(text):
        return ActionIntent(intent=ActionType.SET_ALARM, alarm_time=text)

    m = _OPEN_URL_RE.search(text)
    if m:
        site    = m.group("site").strip().lower().rstrip(".")
        browser = m.group("browser")
        if site in _KNOWN_SITES or _URL_RE.search(site):
            extra = {"browser": browser} if browser else {}
            return ActionIntent(intent=ActionType.OPEN_URL, target=site, extra=extra)

    m = _OPEN_APP_RE.search(text)
    if m:
        app = m.group("app").strip().rstrip(".")
        # Strip trailing noise phrases that may be captured by the greedy regex
        app = re.sub(
            r"\s+(?:for\s+me|please|now|already|quickly|asap|right\s+now|right\s+away|"
            r"immediately|pls|for\s+me\s+please)\s*$",
            "", app, flags=re.IGNORECASE
        ).strip()
        app = re.sub(r"\s+app(?:lication)?\s*$", "", app, flags=re.IGNORECASE).strip()
        if app:
            return ActionIntent(intent=ActionType.OPEN_APP, target=app)

    return ActionIntent(intent=ActionType.UNKNOWN)


# ============================================================================
# Phase 1: Deterministic Fast-Path Parser (English + Romanised Telugu)
# ============================================================================
from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class IntentResult:
    """Outcome of deterministic fast-path or structured intent parsing."""
    intent: str
    confidence: float
    is_fast_path: bool
    target: Optional[str] = None
    parameters: Dict[str, Any] = field(default_factory=dict)
    raw_utterance: str = ""


class FastPathParser:
    """
    Deterministic rule table and regex matcher for high-frequency user actions:
    Volume, Brightness, System Time/Date, Battery, Stop/Cancel, Mute/Unmute,
    and Common Applications (WhatsApp, Spotify, YouTube, Chrome, Notepad, Calculator, Camera).

    Supports English and romanised Telugu.
    Returns IntentResult with confidence=1.0 and is_fast_path=True on exact match.
    Returns NO_MATCH with confidence=0.0 on unsupported phrasing or ambiguity (never guesses).
    """

    _APPS = {
        "whatsapp": ("whatsapp", r"\b(?:whatsapp|what's\s*app)\b"),
        "spotify": ("spotify", r"\bspotify\b"),
        "youtube": ("youtube", r"\byoutube\b"),
        "chrome": ("chrome", r"\b(?:google\s+chrome|chrome)\b"),
        "notepad": ("notepad", r"\bnotepad\b"),
        "calculator": ("calculator", r"\bcalculator\b"),
        "camera": ("camera", r"\bcamera\b"),
    }

    @classmethod
    def parse(cls, text: str) -> IntentResult:
        if not text:
            return IntentResult(intent="NO_MATCH", confidence=0.0, is_fast_path=False, raw_utterance="")

        raw = text
        clean = " ".join(text.strip().lower().split())
        clean = clean.rstrip(".?!,")

        # 1. Stop / Cancel (English + Romanised Telugu)
        if clean in ("stop", "cancel", "abort", "shut up", "pause", "aapu", "vaddu", "oddu", "aapandi", "vaddandi", "raddhu cheyyi"):
            return IntentResult(intent="system.stop", confidence=1.0, is_fast_path=True, raw_utterance=raw)

        # 2. System Time (English + Romanised Telugu)
        if clean in (
            "what time is it", "what's the time", "current time", "tell me the time",
            "time please", "time entha", "ippudu time entha", "samayam entha", "ippudu samayam entha"
        ):
            return IntentResult(intent="system.time", confidence=1.0, is_fast_path=True, raw_utterance=raw)

        # 3. System Date (English + Romanised Telugu)
        if clean in (
            "what is the date", "what's today's date", "today's date", "current date",
            "what day is it today", "eroju date enti", "eroju tarikh enti", "eroju em roju", "date enti"
        ):
            return IntentResult(intent="system.date", confidence=1.0, is_fast_path=True, raw_utterance=raw)

        # 4. Hardware Battery (English + Romanised Telugu)
        if clean in (
            "battery level", "battery status", "how much battery is left",
            "battery percentage", "check battery", "battery entha undi",
            "charge entha undi", "battery status enti"
        ):
            return IntentResult(intent="system.battery", confidence=1.0, is_fast_path=True, raw_utterance=raw)

        # 5. Volume Controls (English + Romanised Telugu)
        # 5a. Mute / Unmute
        if clean in ("mute", "mute audio", "mute volume", "silence audio", "sound aapeyi", "mute cheyyi"):
            return IntentResult(intent="device.volume", confidence=1.0, is_fast_path=True, parameters={"action": "mute"}, raw_utterance=raw)
        if clean in ("unmute", "unmute audio", "unmute volume", "unmute cheyyi", "sound on cheyyi"):
            return IntentResult(intent="device.volume", confidence=1.0, is_fast_path=True, parameters={"action": "unmute"}, raw_utterance=raw)

        # 5b. Volume Up
        if clean in ("volume up", "increase volume", "turn up the volume", "louder", "sound penchu", "volume penchu", "sound ekkuva cheyyi"):
            return IntentResult(intent="device.volume", confidence=1.0, is_fast_path=True, parameters={"action": "up"}, raw_utterance=raw)

        # 5c. Volume Down
        if clean in ("volume down", "decrease volume", "turn down the volume", "lower volume", "quieter", "sound thagginchu", "volume thagginchu", "sound thakkuva cheyyi"):
            return IntentResult(intent="device.volume", confidence=1.0, is_fast_path=True, parameters={"action": "down"}, raw_utterance=raw)

        # 5d. Set Volume to X
        m_vol = re.match(r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?$", clean)
        if m_vol:
            lvl = int(m_vol.group(1))
            if 0 <= lvl <= 100:
                return IntentResult(intent="device.volume", confidence=1.0, is_fast_path=True, parameters={"action": "set", "level": lvl}, raw_utterance=raw)

        # 6. Screen Brightness (English + Romanised Telugu)
        # 6a. Brightness Up
        if clean in ("brightness up", "increase brightness", "screen brighter", "brightness penchu", "velugu penchu"):
            return IntentResult(intent="device.brightness", confidence=1.0, is_fast_path=True, parameters={"action": "up"}, raw_utterance=raw)

        # 6b. Brightness Down
        if clean in ("brightness down", "decrease brightness", "dim screen", "brightness thagginchu", "velugu thagginchu"):
            return IntentResult(intent="device.brightness", confidence=1.0, is_fast_path=True, parameters={"action": "down"}, raw_utterance=raw)

        # 6c. Set Brightness to X
        m_bright = re.match(r"^(?:set\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?$", clean)
        if m_bright:
            lvl = int(m_bright.group(1))
            if 0 <= lvl <= 100:
                return IntentResult(intent="device.brightness", confidence=1.0, is_fast_path=True, parameters={"action": "set", "level": lvl}, raw_utterance=raw)

        # 7. Common App Launching (English + Romanised Telugu)
        # English: "open/launch <app>"
        m_open_en = re.match(r"^(?:open|launch|start)(?:\s+the)?\s+([a-z0-9\s]+)$", clean)
        if m_open_en:
            candidate = m_open_en.group(1).strip()
            for app_key, (app_name, pattern) in cls._APPS.items():
                if re.search(pattern, candidate):
                    return IntentResult(intent="desktop.open", confidence=1.0, is_fast_path=True, target=app_name, parameters={"app": app_name}, raw_utterance=raw)

        # Romanised Telugu: "<app> open cheyyi / thera"
        m_open_te = re.match(r"^([a-z0-9\s]+)\s+(?:open\s+cheyyi|thera)$", clean)
        if m_open_te:
            candidate = m_open_te.group(1).strip()
            for app_key, (app_name, pattern) in cls._APPS.items():
                if re.search(pattern, candidate):
                    return IntentResult(intent="desktop.open", confidence=1.0, is_fast_path=True, target=app_name, parameters={"app": app_name}, raw_utterance=raw)

        # Low confidence / unhandled phrasing -> NO_MATCH (never guess)
        return IntentResult(intent="NO_MATCH", confidence=0.0, is_fast_path=False, raw_utterance=raw)


def parse_fast_path(text: str) -> IntentResult:
    """Convenience helper for fast path intent recognition."""
    return FastPathParser.parse(text)
