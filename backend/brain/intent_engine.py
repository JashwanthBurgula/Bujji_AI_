"""

brain/intent_engine.py -- High-precision Intent Engine for Bujji SI Core.

Parses natural-language requests into structured TaskState intents:

- Action, Target, Recipient, Channel, Message, Parameters, RiskLevel.

- Fast-path deterministic parsing (<1 ms) for natural patterns:

  - "Message Annaya Hello Annaya on WhatsApp"

  - "Send Annaya a WhatsApp saying Hello Annaya"

  - "Tell Annaya hello on WhatsApp"

  - "Tell my brother I'll be home in 20 minutes"

  - "Open ChatGPT and type 'Explain Q-learning'"

  - "Open ChatGPT and ask it to explain reinforcement learning"

  - "Open Notepad"

  - Compound instructions: "Open ChatGPT, ask it to analyze X, then open VS Code"

"""

from __future__ import annotations

import logging

import re

from typing import Any, Dict, Optional, Tuple

from brain.task_state import RiskLevel, TaskState, TaskType

logger = logging.getLogger("bujji.brain.intent")

# ── WhatsApp Natural Language Patterns ─────────────────────────────────────────

_WHATSAPP_CHAN = r"(?:\s+(?:on|in|with|via)\s+whatsapp)?"

_WHATSAPP_CALL_PATTERNS = [

    # 1. "(a) (voice/video) call/called to <recipient> (with/on/via whatsapp)"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:a\s+)?(?P<type>voice|video)?\s*call(?:ed|ing)?\s+(?:to\s+)?(?P<recipient>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 2. "make/place a (voice/video) call/called to <recipient> (with/on/via whatsapp)"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:make|start|place|do|give|connect)\s+(?:a\s+|an\s+|up[, ]*)?(?:whatsapp\s+)?(?P<type>voice|video)?\s*call(?:ed|ing)?\s+(?:to\s+)?(?P<recipient>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 3. "call <recipient> (on/with/via whatsapp) (voice/video)?"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?call(?:ed|ing)?\s+(?:to\s+)?(?P<recipient>.+?)\s+(?:on|with|via|in)\s+whatsapp(?:\s+(?P<type>voice|video))?$",

        re.I,

    ),

    # 4. "whatsapp (voice/video) call (to) <recipient>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?whatsapp\s+(?P<type>voice|video)?\s*call(?:ed|ing)?\s+(?:to\s+)?(?P<recipient>.+?)$",

        re.I,

    ),

]

_WHATSAPP_PATTERNS = [

    # 0a. "Send (a) Hello Message to <recipient> with WhatsApp"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:send\s+(?:a\s+|an\s+|the\s+)?(?:message\s+)?|message\s+)(?P<msg>.+?)(?:\s+message)?\s+to\s+(?P<recipient>.+?)\s+(?:on|in|with|via)\s+whatsapp\s*$",

        re.I,

    ),

    # 0b. "Hello (Message) to <recipient> on WhatsApp" (without leading 'send')

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?P<msg>.+?)(?:\s+message)?\s+to\s+(?P<recipient>.+?)\s+(?:on|in|with|via)\s+whatsapp\s*$",

        re.I,

    ),

    # 1. "send (a) message to <recipient> saying <msg>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?send\s+(?:a\s+)?message\s+to\s+(?P<recipient>.+?)(?:\s+(?:saying|that|with\s+message|with)\s+(?P<msg>.+?))?{_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 1b. "text <recipient> saying <msg>" or "text <recipient> <msg>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?text\s+(?P<recipient>[a-zA-Z0-9_\s]{{2,30}}?)\s+(?:saying\s+|that\s+|with\s+)?(?P<msg>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 2. "send <msg> (message) to <recipient> (with/on whatsapp)" or "send (a) message <msg> to <recipient>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?send\s+(?:a\s+)?(?:message\s+)?(?P<msg>.+?)(?:\s+message)?\s+to\s+(?P<recipient>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 3. "in whatsapp, open the chat of <recipient> and send <msg>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:in\s+whatsapp[,:\s]+)?(?:open\s+(?:the\s+)?chat\s+of\s+)?(?!(?:open|launch|start|go\s+to)\s+whatsapp\b)(?P<recipient>.+?)\s+and\s+send\s+(?:a\s+message\s+|message\s+)?(?P<msg>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 4. message <msg> to <recipient> (on whatsapp)

    re.compile(

        rf'''^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?message\s+(?P<msg>['"].+?['"])\s+to\s+(?P<recipient>.+?){_WHATSAPP_CHAN}$''',

        re.I,

    ),

    # 5. message <recipient> <msg> on whatsapp

    re.compile(

        r'''^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?message\s+(?P<recipient>.+?)\s+(?:saying\s+|that\s+)?(?P<msg>['"].+?['"]|.+?)\s+on\s+whatsapp\b''',

        re.I,

    ),

    # 6. send <recipient> a whatsapp (saying/with) <msg>

    re.compile(

        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?send\s+(?P<recipient>.+?)\s+a\s+whatsapp\s+(?:message\s+)?(?:saying\s+|with\s+message\s+|that\s+)?(?P<msg>.+?)$",

        re.I,

    ),

    # 7. send a whatsapp (message) to <recipient> saying <msg>

    re.compile(

        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?send\s+(?:a\s+)?whatsapp\s+(?:message\s+)?to\s+(?P<recipient>.+?)\s+(?:saying\s+|that\s+|with\s+)?(?P<msg>.+?)$",

        re.I,

    ),

    # 7b. whatsapp <recipient> <msg> ("whatsapp Amma I reached home")

    re.compile(

        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?whatsapp\s+(?!call\b)(?P<recipient>\S+(?:\s+(?:mama|anna|akka|sir|ji|bro))?)\s+(?:saying\s+|that\s+|with\s+)?(?P<msg>.+?)$",

        re.I,

    ),

    # 8. tell my brother / annaya that <msg> (default messaging channel -> whatsapp)

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?tell\s+(?P<recipient>my\s+brother|my\s+sister|my\s+father|my\s+mother|my\s+mom|my\s+dad|annaya|anna|amma|mom|nanna|dad|ravi|karthik|ananya|anaya|bujji)\s+(?:that\s+|saying\s+)?(?P<msg>.+?){_WHATSAPP_CHAN}$",

        re.I,

    ),

    # 9. tell <recipient> <msg> (on whatsapp) — exclude pronouns/conversational starters ("tell me a joke", "tell us ...")
    re.compile(
        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?tell\s+"
        rf"(?!(?:me|us|him|her|them|it|about|more|something|anything|everything|nothing|a|an|the|why|how|what|when|where|who|whether|if|that)\b)"
        rf"(?P<recipient>\w+)\s+(?P<msg>.+?){_WHATSAPP_CHAN}$",
        re.I,
    ),

]

# ── ChatGPT Automation Patterns ───────────────────────────────────────────────

_CHATGPT_TOKEN = r"(?:chat\s*s?\s*g?pt|chatgpt|chatsgpt|chatsypt|chat\s*gbt|chad\s*gpt|charge\s*g?pt|chargept|chat\s*jpt)"

_CHATGPT_PATTERNS = [

    # 1. "Open ChatGPT Search for <prompt>" or "Open ChatGPT and type/search <prompt>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?open\s+{_CHATGPT_TOKEN}\s+(?:and\s+)?(?:start\s+(?:a\s+)?new\s+chat\s+and\s+)?(?:search|type|enter|ask|prompt|write\s+(?:a\s+)?prompt)?\s*(?:for|about|to|on)?\s*[:\s]*(?P<prompt>.+?)$",

        re.I,

    ),

    # 2. "Write a prompt (and search)? (on/for/about) <prompt> in/on ChatGPT"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:write|type|enter|send|give)\s+(?:a\s+)?prompt\s+(?:and\s+(?:search|ask)\s+)?(?:on|about|for|to)?\s*(?P<prompt>.+?)\s+(?:in|on|with|to)\s+{_CHATGPT_TOKEN}\b",

        re.I,

    ),

    # 3. "Search chat GPT for <prompt>" / "Search chatsypt for <prompt>"

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:search|find|look\s+up|query|ask)\s+(?:on\s+|in\s+)?{_CHATGPT_TOKEN}\s+(?:for|about|to|on)?\s*(?P<prompt>.+?)$",

        re.I,

    ),

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:search|find|look\s+up|ask)\s+(?:for\s+|about\s+|on\s+)?(?P<prompt>.+?)\s+(?:on|in|with)\s+{_CHATGPT_TOKEN}\b",

        re.I,

    ),

    # 4. "Ask ChatGPT to explain..."

    re.compile(

        rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?ask\s+{_CHATGPT_TOKEN}\s+(?:to\s+explain|to\s+help\s+with|about)?\s*(?P<prompt>.+?)$",

        re.I,

    ),

]

_COMPOUND_DELIMITERS = re.compile(r"\s+then\s+|\s*,\s*then\s+|\s*;\s*then\s+|\s+after\s+that\s+", re.I)

# ── Direct App / URL Patterns ────────────────────────────────────────────────

_OPEN_AND_TYPE_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+|an?\s+)?(?P<app>[\w\s\-\.\+]+?)\s+and\s+(?:type|write|enter|paste|dictate)\s+[:\s]*(?P<text>.+)$",
    re.I,
)

_MOVE_CURSOR_RE = re.compile(
    r"\b(?:move\s+(?:the\s+)?(?:mouse|cursor)\s+to\s+|cursor\s+to\s+)(?P<x>\d+)[,\s]+(?P<y>\d+)\b",
    re.I,
)

_CLICK_RE = re.compile(
    r"\b(?:click\s+(?:at\s+)?(?P<x>\d+)[,\s]+(?P<y>\d+)|click\s+(?:here|now|mouse|left)?|single\s+click)\b",
    re.I,
)

_DOUBLE_CLICK_RE = re.compile(r"\b(?:double\s*click)\b", re.I)
_RIGHT_CLICK_RE = re.compile(r"\b(?:right\s*click)\b", re.I)
_SCROLL_RE = re.compile(r"\b(?:scroll\s+(?P<dir>up|down|top|bottom))\b", re.I)

_OPEN_APP_RE = re.compile(

    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:open|launch|start|run)\s+(?:the\s+|my\s+|an?\s+)?(?P<app>[\w\s\-\.\+]+?)(?:\s+app)?$",

    re.I,

)

class IntentEngine:

    """Classifies user utterance into structured TaskState intents."""

    def parse(self, text: str, language: str = "en") -> TaskState:

        from brain.wake_normalizer import canonicalize_asr_text, strip_wake_vocative

        orig_raw = (text or "").strip()

        task = TaskState(raw_utterance=orig_raw, language=language)

        raw = strip_wake_vocative(canonicalize_asr_text(orig_raw)) or orig_raw

        # 1. Check for compound multi-step tasks ("..., then ...") — require action verbs so prose isn't misclassified

        if _COMPOUND_DELIMITERS.search(raw):

            _sub_parts = [part.strip() for part in _COMPOUND_DELIMITERS.split(raw) if part.strip()]

            _action_verb_re = re.compile(

                r"\b(?:open|launch|start|close|send|message|text|tell|call|play|search|ask|type|run|create|set|mute|check|show|find|go)\b",

                re.I,

            )

            if len(_sub_parts) >= 2 and sum(1 for p in _sub_parts if _action_verb_re.search(p)) >= 2:

                task.task_type = TaskType.COMPOUND_PLAN

                task.action = "compound_plan"

                task.subtype = "sequential"

                task.parameters["sub_commands"] = _sub_parts

                task.log(f"Detected compound plan with {len(_sub_parts)} sub-commands")

                return task

        # 2. Check for ChatGPT automation intent

        for pat in _CHATGPT_PATTERNS:

            m = pat.match(raw)

            if m:

                prompt_text = m.group("prompt").strip()

                prompt_text = prompt_text.strip("'\"")

                prompt_text = re.sub(r"^(?:for|about|to|on)\s+", "", prompt_text, flags=re.I).strip()

                task.task_type = TaskType.CHATGPT_AUTOMATION

                task.action = "chatgpt_prompt"

                task.channel = "browser"

                task.target = "https://chatgpt.com"

                task.message = prompt_text

                task.parameters["prompt"] = prompt_text

                task.risk_level = RiskLevel.SAFE

                task.verification_required = True

                task.log(f"Detected ChatGPT automation: prompt={prompt_text!r}")

                return task

        # Normalize optional "open WhatsApp and ..." prefix for call & messaging intents

        wa_raw = re.sub(

            r"^(?:(?:hey\s+)?bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:open|launch|start|go\s+to)\s+whatsapp\s+(?:and\s+)?",

            "",

            raw,

            flags=re.I,

        ).strip() or raw

        # 3a. Check for WhatsApp calling intent

        for pat in _WHATSAPP_CALL_PATTERNS:

            m = pat.match(wa_raw) or (pat.match(raw) if wa_raw != raw else None)

            if m:

                recipient = m.group("recipient").strip().rstrip(",")

                recipient = re.sub(r"\s+(?:on|in|with|via)\s+whatsapp\s*$", "", recipient, flags=re.I).strip()

                recipient = re.sub(r"^(?:the\s+number\s+|number\s+|contact\s+)", "", recipient, flags=re.I).strip()

                recipient = re.sub(r"^(?:the\s+number\s+|number\s+|contact\s+)", "", recipient, flags=re.I).strip()

                raw_type = m.group("type") if "type" in m.groupdict() and m.group("type") else "voice"

                call_type = "video" if raw_type and "video" in raw_type.lower() else "voice"

                task.task_type = TaskType.WHATSAPP_CALL

                task.action = "make_whatsapp_call"

                task.recipient = recipient

                task.channel = "whatsapp"

                task.parameters["call_type"] = call_type

                task.parameters["channel_explicit"] = bool(re.search(r"\bwhatsapp\b", raw, re.I))

                task.risk_level = RiskLevel.MODERATE

                task.verification_required = True

                task.log(f"Detected WhatsApp call intent: recipient={recipient!r}, call_type={call_type}")

                return task

        # 3b. Check for WhatsApp messaging intent

        for pat in _WHATSAPP_PATTERNS:

            m = pat.match(wa_raw) or (pat.match(raw) if wa_raw != raw else None)

            if m:

                recipient = m.group("recipient").strip().rstrip(",")

                recipient = re.sub(r"\s+(?:on|in|with|via)\s+whatsapp\s*$", "", recipient, flags=re.I).strip()

                raw_m = m.group("msg") if "msg" in m.groupdict() and m.group("msg") else "Hello"

                msg = raw_m.strip().strip("'\"")

                msg = re.sub(r"\s+(?:on|in|with|via)\s+whatsapp\s*$", "", msg, flags=re.I).strip()

                msg = re.sub(r"^(?:bujji[, ]+)?(?:send|message)\s+(?:a\s+|an\s+|the\s+)?", "", msg, flags=re.I).strip()

                msg = re.sub(r"^(?:a|an|the)\s+", "", msg, flags=re.I).strip()

                # Safety guard: if msg contains call keywords, redirect to WHATSAPP_CALL!

                if re.search(r"\bcall(?:ed|ing)?\b", msg, re.I):

                    c_type = "video" if re.search(r"\bvideo\b", msg, re.I) else "voice"

                    task.task_type = TaskType.WHATSAPP_CALL

                    task.action = "make_whatsapp_call"

                    task.recipient = recipient

                    task.channel = "whatsapp"

                    task.parameters["call_type"] = c_type

                    task.parameters["channel_explicit"] = bool(re.search(r"\bwhatsapp\b", raw, re.I))

                    task.risk_level = RiskLevel.MODERATE

                    task.verification_required = True

                    task.log(f"Redirected call keyword message to WhatsApp call intent: recipient={recipient!r}, call_type={c_type}")

                    return task

                if re.search(r"\bmessage\b", msg, flags=re.I):

                    c = re.sub(r"\s*\bmessage\b\s*", " ", msg, flags=re.I).strip()

                    if c:

                        msg = c

                if not msg or msg.lower() in ("message", "a message", "the message"):

                    msg = "Hello"

                task.task_type = TaskType.WHATSAPP_MESSAGE

                task.action = "send_whatsapp_message"

                task.recipient = recipient

                task.channel = "whatsapp"

                task.parameters["channel_explicit"] = bool(re.search(r"\bwhatsapp\b", raw, re.I))

                task.message = msg

                task.risk_level = RiskLevel.MODERATE

                task.verification_required = True

                task.log(f"Detected WhatsApp intent: recipient={recipient!r}, msg={msg!r}")

                return task

        # 4. Check for pure "Open ChatGPT" (just opening without a prompt)

        if re.match(rf"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:open|launch)\s+{_CHATGPT_TOKEN}\s*$", raw, re.I):

            task.task_type = TaskType.BROWSER_WORKFLOW

            task.action = "open_url"

            task.channel = "browser"

            task.target = "https://chatgpt.com"

            task.risk_level = RiskLevel.SAFE

            task.verification_required = True

            task.log("Detected Open ChatGPT navigation")

            return task

        # 5. Check for Web search

        search_match = re.match(r"^(?:bujji[, ]+)?(?:search\s+(?:the\s+web\s+)?(?:for\s+)?|google\s+(?:for\s+)?)(?P<q>.+)$", raw, re.I)

        if search_match:

            query = search_match.group("q").strip()

            task.task_type = TaskType.DIRECT_TOOL

            task.action = "search_web"

            task.target = query

            task.log(f"Detected Web Search: query={query!r}")

            return task

        # 6. Check for confirm_test intent (Phase 4A confirmation pipeline)

        if re.search(r"\b(?:run|execute|start|test)\s+(?:the\s+)?confirm(?:ation)?[\s_-]*test\b|\bconfirm[\s_-]*test\b", raw, re.I):

            task.task_type = TaskType.DIRECT_TOOL

            task.action = "confirm_test"

            task.target = "confirm_test"

            task.parameters = {"action": "confirm_test"}

            task.requires_confirmation = True

            task.confirmation_question = "Are you sure you want to execute confirm test?"

            task.risk_level = RiskLevel.MODERATE

            task.verification_required = True

            task.log("Detected confirm_test intent requiring confirmation")

            return task

        # 6c. Check for compound "Open <app> and type <text>"
        m_open_type = _OPEN_AND_TYPE_RE.match(raw)
        if m_open_type:
            app_name = m_open_type.group("app").strip()
            text_content = m_open_type.group("text").strip().strip("'\"")
            task.task_type = TaskType.COMPOUND_PLAN
            task.action = "os.open_and_type"
            task.target = app_name
            task.parameters = {"app": app_name, "text": text_content}
            task.risk_level = RiskLevel.SAFE
            task.log(f"Detected Open and Type: app={app_name!r} text={text_content[:30]!r}")
            return task

        # 6d. Check for mouse cursor movement / clicking
        m_cursor = _MOVE_CURSOR_RE.search(raw)
        if m_cursor:
            x_coord = int(m_cursor.group("x"))
            y_coord = int(m_cursor.group("y"))
            task.task_type = TaskType.SYSTEM_ACTION
            task.action = "os.move_cursor"
            task.parameters = {"x": x_coord, "y": y_coord}
            task.risk_level = RiskLevel.SAFE
            task.log(f"Detected Mouse Move: ({x_coord}, {y_coord})")
            return task

        if _DOUBLE_CLICK_RE.search(raw):
            task.task_type = TaskType.SYSTEM_ACTION
            task.action = "os.double_click"
            task.parameters = {}
            task.risk_level = RiskLevel.SAFE
            task.log("Detected Mouse Double Click")
            return task

        if _RIGHT_CLICK_RE.search(raw):
            task.task_type = TaskType.SYSTEM_ACTION
            task.action = "os.right_click"
            task.parameters = {}
            task.risk_level = RiskLevel.SAFE
            task.log("Detected Mouse Right Click")
            return task

        m_click = _CLICK_RE.search(raw)
        if m_click and not any(k in raw.lower() for k in ("link", "photo", "button on phone")):
            task.task_type = TaskType.SYSTEM_ACTION
            task.action = "os.click"
            x_val, y_val = m_click.group("x"), m_click.group("y")
            if x_val and y_val:
                task.parameters = {"x": int(x_val), "y": int(y_val)}
            else:
                task.parameters = {}
            task.risk_level = RiskLevel.SAFE
            task.log(f"Detected Mouse Click: params={task.parameters}")
            return task

        m_scroll = _SCROLL_RE.search(raw)
        if m_scroll:
            s_dir = m_scroll.group("dir").lower()
            task.task_type = TaskType.SYSTEM_ACTION
            task.action = "os.scroll"
            task.parameters = {"direction": s_dir}
            task.risk_level = RiskLevel.SAFE
            task.log(f"Detected Scroll: {s_dir}")
            return task

        # 7. Check for standard App Launch (e.g. "Open Notepad", "Open VS Code")

        m_app = _OPEN_APP_RE.match(raw)

        if m_app:

            app_name = m_app.group("app").strip()

            task.task_type = TaskType.APP_LAUNCH

            task.action = "open_app"

            task.target = app_name

            task.risk_level = RiskLevel.SAFE

            task.verification_required = True

            task.log(f"Detected App Launch: app={app_name!r}")

            return task

        # 7. Check for Music playback intent

        m_music_app = re.match(

            r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:play|put\s+on)\s+(?P<query>.+?)\s+on\s+(?P<app>spotify|youtube(?:\s+music)?|vlc|groove)\s*$",

            raw,

            re.I,

        )

        if m_music_app:

            q = m_music_app.group("query").strip()

            app = m_music_app.group("app").strip()

            task.task_type = TaskType.MEDIA_CONTROL

            task.action = "music.play"

            task.target = q

            task.parameters = {"query": q, "app": app, "kind": "track"}

            task.log(f"Detected music playback on {app}: {q!r}")

            return task

        m_music = re.match(

            r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:play|put\s+on)\s+(?:me\s+|the\s+song\s+|the\s+track\s+|some\s+)?(?P<query>.+?)(?:\s+song|\s+track)?$",

            raw,

            re.I,

        )

        if m_music and not re.search(r"\b(?:game|video|movie|role)\b", raw, re.I):

            q = m_music.group("query").strip()

            task.task_type = TaskType.MEDIA_CONTROL

            task.action = "music.play"

            task.target = q

            task.parameters = {

                "query": q,

                "kind": "track" if q.lower() not in ("music", "songs", "tunes") else "generic",

            }

            task.log(f"Detected music playback: {q!r}")

            return task

        # 8. Check for Alarm intent

        m_alarm = re.match(

            r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:set\s+(?:an?\s+)?alarm|wake\s+me\s+up)\s+(?:for|at)\s+(?P<time>.+)$",

            raw,

            re.I,

        )

        if m_alarm:

            t_str = m_alarm.group("time").strip()

            task.task_type = TaskType.DIRECT_TOOL

            task.action = "scheduler.set_alarm"

            task.target = t_str

            task.parameters = {"time_str": raw}

            task.log(f"Detected Alarm request: {t_str!r}")

            return task

        # 9. Check for Timer intent

        m_timer = re.match(

            r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:set\s+(?:a\s+)?timer|start\s+(?:a\s+)?timer|timer\s+for)\s+(?:for\s+)?(?P<dur>.+)$",

            raw,

            re.I,

        )

        if m_timer:

            d_str = m_timer.group("dur").strip()

            task.task_type = TaskType.DIRECT_TOOL

            task.action = "scheduler.set_timer"

            task.target = d_str

            task.parameters = {"duration_str": raw}

            task.log(f"Detected Timer request: {d_str!r}")

            return task

        # 10. Fallback to knowledge query / LLM

        task.task_type = TaskType.KNOWLEDGE_QUERY

        task.action = "llm_generate"

        task.log("Classified as general conversational / knowledge query")

        return task

# Global singleton

intent_engine = IntentEngine()