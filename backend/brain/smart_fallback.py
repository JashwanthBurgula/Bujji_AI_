"""
brain/smart_fallback.py -- Single-call Gemini/LLM structured action fallback.

When deterministic regexes in ToolRouter miss a natural-language, bilingual
(English/Telugu/Tenglish), or conversational command phrasing, this module
asks Gemini ONCE (JSON mode) whether the user wants a real computer/WhatsApp/OS
action or a direct conversational reply.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional, Tuple

logger = logging.getLogger("bujji.brain.smart_fallback")

_ACTION_CUE_RE = re.compile(
    r"\b(?:"
    r"open|launch|start|close|shut\s+down|quit|exit|kill|terminate|stop|"
    r"send|message|text|ping|whatsapp|call|ring|dial|"
    r"play|pause|resume|skip|next|previous|volume|mute|unmute|brightness|"
    r"search|google|youtube|chatgpt|claude|gemini|perplexity|github|browser|website|"
    r"timer|alarm|remind|reminder|schedule|"
    r"screenshot|snap|capture|lock|screen|window|"
    r"file|folder|directory|downloads|desktop|script|code|python|run|execute|clean|organi[sz]e|"
    r"delete|remove|create|write|read|copy|paste|"
    r"turn\s+(?:on|off)|enable|disable|wifi|bluetooth|settings|"
    # Common Telugu / Tenglish imperative action verbs
    r"cheyyi|chey|cheyandi|thera|teruvu|pampu|pampinchu|aapu|pettu|pettandi|chudu|chupinchu|vethuku"
    r")\b",
    re.IGNORECASE,
)

# Leading vocative stripped before conversational/QA precedence check
_VOCATIVE_PREFIX_RE = re.compile(
    r"^(?:hey\s+|hi\s+|ok\s+|okay\s+)?bujji[\s,.:!?-]+",
    re.IGNORECASE,
)

# Conversational / knowledge / joke / facts / time starters NEVER route to open_url
_PURE_QA_PREFIX_RE = re.compile(
    r"^(?:who\s+is|who\s+was|who\s+are|what\s+is|what\s+are|what\s+does|what\s+was|what'?s|"
    r"why\s+is|why\s+do|why\s+does|how\s+does|how\s+do\s+i|how\s+to|when\s+is|where\s+is|"
    r"explain|define|tell\s+me\b|tell\s+us\b|give\s+me\b|share\s+a\s+joke|make\s+me\s+laugh|"
    r"(?:five|three|ten|\d+)\s+facts\b|a\s+joke\b|joke\b)\b",
    re.IGNORECASE,
)


def is_conversational_query(text: str) -> bool:
    """True when an utterance is conversational/QA/joke/facts/time and must never open a URL."""
    cleaned = _VOCATIVE_PREFIX_RE.sub("", (text or "").strip())
    if not cleaned:
        return False
    return bool(_PURE_QA_PREFIX_RE.match(cleaned))


def looks_like_action_request(text: str) -> bool:
    """Return True when an unmatched utterance looks like an actionable user command."""
    t = _VOCATIVE_PREFIX_RE.sub("", (text or "").strip())
    if not t:
        return False
    # Telugu script commands containing common Telugu verb endings/nouns
    if any("\u0C00" <= ch <= "\u0C7F" for ch in t):
        if any(tok in t for tok in ("ఓపెన్", "క్లోజ్", "కాల్", "మెసేజ్", "వాట్సాప్", "పాట", "వాల్యూమ్", "టైమర్", "అలారం", "రిమైండర్", "చెయ్యి", "పంపు", "తెరువు")):
            return True
    if _PURE_QA_PREFIX_RE.match(t) and not re.search(
        r"\b(?:whatsapp|screenshot|volume|brightness|battery|cpu|ram|disk|my\s+screen|on\s+screen|chrome|youtube|spotify|notepad|timer|alarm)\b",
        t,
        re.IGNORECASE,
    ):
        return False
    # Even if a site name appears inside "tell me five facts about...", conversational wins
    if re.match(r"^(?:tell\s+me|tell\s+us|give\s+me)\b", t, re.IGNORECASE) and not re.search(
        r"\b(?:on\s+whatsapp|send\s+|open\s+|launch\s+|search\s+|volume|brightness|timer|alarm|screenshot)\b",
        t,
        re.IGNORECASE,
    ):
        return False
    return bool(_ACTION_CUE_RE.search(t))


_PLANNER_PROMPT = """You are Bujji's ultra-fast action dispatcher.
Convert the user's spoken request (English, Telugu, or Tenglish) into ONE JSON object.
Choose one "action":
- "open_app": {"action":"open_app","target":"<app name>"}
- "close_app": {"action":"close_app","target":"<app name>"}
- "open_url": {"action":"open_url","target":"<site or URL>"}
- "search_web": {"action":"search_web","query":"<search query>"}
- "search_youtube": {"action":"search_youtube","query":"<video query>"}
- "search_ai": {"action":"search_ai","site":"claude|chatgpt|gemini|perplexity|github","query":"<prompt or search query>"}
- "play_music": {"action":"play_music","query":"<song/artist or music>","app":"youtube|youtube music|spotify|"}
- "send_whatsapp_message": {"action":"send_whatsapp_message","recipient":"<name/relation/phone>","message":"<clean message body>"}
- "make_whatsapp_call": {"action":"make_whatsapp_call","recipient":"<name/relation/phone>","call_type":"voice|video"}
- "volume": {"action":"volume","op":"up|down|mute|unmute|set","level":50}
- "brightness": {"action":"brightness","op":"up|down|set","level":50}
- "screenshot": {"action":"screenshot"}
- "lock_screen": {"action":"lock_screen"}
- "screen_vision": {"action":"screen_vision","query":"<what to check on screen>"}
- "set_timer": {"action":"set_timer","seconds":60}
- "set_reminder": {"action":"set_reminder","utterance":"<original request>"}
- "autonomous_os": {"action":"autonomous_os","goal":"<OS/file/terminal/multi-step task>"}
- "reply": {"action":"reply","text":"<concise 1-2 sentence spoken reply in user's language>"}

Rules:
1. Prefer real tools whenever the user asks to perform an action.
2. Output strictly valid JSON with no markdown fences."""


def _parse_json_payload(raw: str) -> Optional[dict[str, Any]]:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        cleaned = m.group(0)
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _dispatch_action_payload(payload: dict[str, Any], original_text: str, lang: str = "en") -> Optional[Tuple[str, str]]:
    action = str(payload.get("action") or "").strip().lower()
    if not action:
        return None

    if action == "reply":
        txt = str(payload.get("text") or "").strip()
        return ("smart_reply", txt) if txt else None

    if action == "open_app":
        from actions.app_launcher import launch_app
        res = launch_app(str(payload.get("target") or "").strip())
        return ("smart_action", res.message)

    if action == "close_app":
        from actions.app_launcher import close_app
        res = close_app(str(payload.get("target") or "").strip())
        return ("smart_action", res.message)

    if action == "open_url":
        # Hard guard: conversational/QA/joke/facts utterances NEVER become browser URLs
        if is_conversational_query(original_text) and not re.search(
            r"\b(?:open|launch|go\s+to|visit|show\s+me)\b", original_text, re.IGNORECASE
        ):
            logger.info("[SmartFallback] Blocked open_url for conversational query: %r", original_text[:80])
            return None
        from actions.browser_launcher import open_url
        explicit_fg = bool(re.search(r"\b(?:open|launch|show\s+me)\b", original_text, re.IGNORECASE))
        res = open_url(str(payload.get("target") or "").strip(), show_foreground=explicit_fg)
        return ("smart_action", res.message)

    if action == "search_web":
        from actions.system_actions import search_web
        res = search_web(str(payload.get("query") or payload.get("target") or "").strip())
        return ("smart_action", res.message)

    if action == "search_youtube":
        from actions.browser_launcher import search_youtube
        q = str(payload.get("query") or payload.get("target") or "").strip()
        if re.search(r"\b(?:show\s+me|open\s+youtube)\b", original_text, re.IGNORECASE):
            res = search_youtube(q, show_foreground=True)
        else:
            res = search_youtube(q)
        return ("smart_action", res.message)

    if action == "search_ai":
        from actions.browser_launcher import search_site
        site = str(payload.get("site") or "chatgpt").strip()
        q = str(payload.get("query") or payload.get("target") or "").strip()
        if re.search(r"\bshow\s+me\b", original_text, re.IGNORECASE):
            res = search_site(site, q, show_foreground=True)
        else:
            res = search_site(site, q)
        return ("smart_action", res.message)

    if action == "play_music":
        from actions.music_player import play_music
        q = str(payload.get("query") or payload.get("target") or "music").strip()
        app = str(payload.get("app") or "").strip() or None
        res = play_music(q, preferred_app=app)
        return ("smart_action", res.message)

    if action == "send_whatsapp_message":
        from computer.application_agent import application_agent
        recip = str(payload.get("recipient") or "").strip()
        msg = str(payload.get("message") or "Hello").strip()
        if not recip:
            return None
        from kernel_bridge.guard import check_tool_guard

        g = check_tool_guard(
            "whatsapp.send",
            {"recipient": recip, "message": msg},
            target=recip,
            raw_text=original_text,
            recipient=recip,
        )
        if g is not None and not g.allowed:
            return ("super_brain", g.spoken_message or "Blocked by safety policy.")
        res = application_agent.send_whatsapp_message(recip, msg)
        return ("super_brain", str(res.get("message") or f"Message sent to {recip}."))

    if action == "make_whatsapp_call":
        from computer.application_agent import application_agent
        recip = str(payload.get("recipient") or "").strip()
        ctype = str(payload.get("call_type") or "voice").strip().lower()
        if not recip:
            return None
        from kernel_bridge.guard import check_tool_guard

        g = check_tool_guard(
            "whatsapp.call",
            {"recipient": recip, "call_type": ctype},
            target=recip,
            raw_text=original_text,
            recipient=recip,
        )
        if g is not None and not g.allowed:
            return ("whatsapp_call", g.spoken_message or "Blocked by safety policy.")
        res = application_agent.make_whatsapp_call(recip, call_type=ctype)
        return ("whatsapp_call", str(res.get("message") or f"Calling {recip} on WhatsApp."))

    if action == "volume":
        from tools.system_tools import volume_tool
        op = str(payload.get("op") or "up").strip().lower()
        lvl = payload.get("level")
        cmd = f"set volume to {lvl}" if op == "set" and lvl is not None else f"volume {op}"
        return ("volume", volume_tool(cmd))

    if action == "brightness":
        try:
            import screen_brightness_control as sbc
            op = str(payload.get("op") or "up").strip().lower()
            cur_list = sbc.get_brightness(display=0)
            cur = cur_list[0] if isinstance(cur_list, list) and cur_list else int(cur_list)
            if op == "set" and payload.get("level") is not None:
                target_lvl = max(0, min(100, int(payload["level"])))
            elif op == "down":
                target_lvl = max(0, cur - 15)
            else:
                target_lvl = min(100, cur + 15)
            sbc.set_brightness(target_lvl, display=0)
            return ("smart_action", f"Brightness set to {target_lvl}%.")
        except Exception as e:
            logger.debug("[SmartFallback] Brightness control unavailable: %s", e)
            return ("smart_action", "I couldn't adjust screen brightness on this display.")

    if action == "screenshot":
        from actions.system_actions import take_screenshot
        return ("smart_action", take_screenshot().message)

    if action == "lock_screen":
        from actions.system_actions import lock_screen
        return ("smart_action", lock_screen().message)

    if action == "screen_vision":
        from tools.screen_vision_tool import screen_vision_handler
        out = screen_vision_handler(str(payload.get("query") or original_text))
        return ("screen_vision", out) if out else None

    if action == "set_timer":
        from tools.os_assistant import _default_store
        from actions.action_router import ActionRouter
        from actions.models import ActionIntent, ActionType
        secs = int(payload.get("seconds") or 60)
        res = ActionRouter(_default_store()).dispatch(ActionIntent(intent=ActionType.SET_TIMER, duration_seconds=secs))
        return ("action_engine", res.message)

    if action == "set_reminder":
        from tools.os_assistant import _default_store
        from tools.action_tool import make_action_handler
        out = make_action_handler(_default_store())(str(payload.get("utterance") or original_text))
        return ("scheduler", out) if out else None

    if action == "autonomous_os":
        from tools.autonomous_os_tool import autonomous_os_handler
        from kernel_bridge.guard import check_tool_guard

        goal = str(payload.get("goal") or original_text)
        g = check_tool_guard("autonomous_os", {"goal": goal}, target=goal[:120], raw_text=original_text)
        if g is not None and not g.allowed:
            return ("autonomous_os", g.spoken_message or "Blocked by safety policy.")
        out = autonomous_os_handler(goal)
        return ("autonomous_os", out) if out else None

    return None


def extract_natural_command(text: str) -> Optional[dict[str, Any]]:
    """Deterministic context-free extraction for messy spoken WhatsApp/message phrasings.

    Works offline without any LLM round-trip, e.g.:
      - 'send a where are you message to Ravi in WhatsApp'
      - 'send where are you message to Ravi'
      - 'text Ravi asking where are you'
      - 'tell Ravi I will be late on WhatsApp'
    """
    cleaned = _VOCATIVE_PREFIX_RE.sub("", (text or "").strip())
    cleaned = cleaned.strip(" .,!?")
    if not cleaned:
        return None

    patterns = (
        # "send (a) <msg> message to <recip> (in/on whatsapp)"
        re.compile(
            r"^send\s+(?:a\s+|an\s+|the\s+)?(?P<msg>.+?)\s+message\s+to\s+(?P<recip>.+?)(?:\s+(?:in|on)\s+whatsapp)?$",
            re.IGNORECASE,
        ),
        # "send (a) message to <recip> (saying/that/asking) <msg>"
        re.compile(
            r"^send\s+(?:a\s+|an\s+)?message\s+to\s+(?P<recip>.+?)\s+(?:saying|that|asking)\s+(?P<msg>.+?)(?:\s+(?:in|on)\s+whatsapp)?$",
            re.IGNORECASE,
        ),
        # "text/message/ping <recip> (saying/asking/that) <msg>"
        re.compile(
            r"^(?:text|message|ping)\s+(?P<recip>.+?)\s+(?:saying|asking|that)\s+(?P<msg>.+?)(?:\s+(?:in|on)\s+whatsapp)?$",
            re.IGNORECASE,
        ),
        # "tell <recip> <msg> on/in whatsapp"
        re.compile(
            r"^tell\s+(?P<recip>.+?)\s+(?:that\s+)?(?P<msg>.+?)\s+(?:in|on)\s+whatsapp$",
            re.IGNORECASE,
        ),
    )
    for pat in patterns:
        m = pat.match(cleaned)
        if m:
            recip = m.group("recip").strip(" ,.!?")
            msg = m.group("msg").strip(" ,.!?")
            if recip and msg:
                return {
                    "action": "send_whatsapp_message",
                    "recipient": recip,
                    "message": msg,
                }
    return None


def try_smart_action_fallback(
    text: str,
    llm: Any,
    language: str = "en",
) -> Optional[Tuple[str, str]]:
    """
    If text looks like an actionable command missed by regexes, first try deterministic
    natural-phrasing extraction, then ask Gemini/LLM once for structured JSON action dispatch.
    Returns (tool_name, reply_text) or None to let normal LLM chat run.
    """
    if not looks_like_action_request(text):
        return None

    natural_payload = extract_natural_command(text)
    if natural_payload is not None:
        logger.info("[SmartFallback] Deterministic natural command parsed: action=%s", natural_payload.get("action"))
        dispatched = _dispatch_action_payload(natural_payload, text, lang=language)
        if dispatched is not None:
            return dispatched

    client = getattr(llm, "_client", None)
    model = getattr(llm, "model", None)
    if client is None or not model:
        return None

    try:
        from google.genai import types
        config_kwargs = dict(
            system_instruction=_PLANNER_PROMPT,
            response_mime_type="application/json",
            temperature=0.0,
            max_output_tokens=180,
        )
        # Attach zero thinking budget on 2.5 Flash models; skip on flash-lite which rejects it with 400.
        if "flash-lite" not in str(model).lower():
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

        models_to_try = [model]
        for alt in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"):
            if alt not in models_to_try:
                models_to_try.append(alt)

        resp = None
        for cur_mdl in models_to_try:
            try:
                cur_cfg = dict(config_kwargs)
                if "flash-lite" in str(cur_mdl).lower():
                    cur_cfg.pop("thinking_config", None)
                resp = client.models.generate_content(
                    model=cur_mdl,
                    contents=f"User ({language}): {text}",
                    config=types.GenerateContentConfig(**cur_cfg),
                )
                if resp and (resp.text or "").strip():
                    break
            except Exception as inner_exc:
                err_l = str(inner_exc).lower()
                if "thinking_config" in config_kwargs and "400" in err_l:
                    config_kwargs.pop("thinking_config", None)
                    continue
                if any(k in err_l for k in ("503", "unavailable", "429", "quota", "504", "deadline")):
                    logger.warning("[SmartFallback] Model %s transient error: %s; trying next", cur_mdl, inner_exc)
                    continue
                break

        if not resp:
            return None
        payload = _parse_json_payload(resp.text or "")
        if not payload:
            return None
        logger.info("[SmartFallback] Parsed action JSON: %s", payload)
        return _dispatch_action_payload(payload, text, lang=language)
    except Exception as e:
        logger.warning("[SmartFallback] Action routing failed (%s); falling back to chat LLM", e)
        return None
