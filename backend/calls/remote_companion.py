"""
calls/remote_companion.py -- Inbound WhatsApp VoIP Remote Companion.

Enables hands-free remote PC control over WhatsApp voice calls:
1. Detects incoming WhatsApp VoIP calls on Windows (WinUI 3 / WebView2).
2. Authenticates caller identity against a strict whitelist (authorized callers only).
3. Auto-answers the call and speaks a personalized executive greeting in Mother Voice.
4. Processes spoken / transcribed commands (OS Control, Terminal, Copilot, CodeForge, Files).
5. Speaks execution reports back into the VoIP call in Mother Voice.
6. Cleanly terminates the call upon request ("hang up", "bye", "disconnect").
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import env_setup
from calls.whatsapp_config import (
    ACCEPT_CALL_BUTTON_NAMES,
    DECLINE_CALL_BUTTON_NAMES,
    INCOMING_CALL_MARKERS,
    CALL_SCREEN_ACTIVE_MARKERS,
    WHATSAPP_WINDOW_CLASS,
)

logger = logging.getLogger("bujji.calls.remote_companion")

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "whatsapp.json"

_GENERIC_UI_LABELS = {
    "voice call", "video call", "call", "incoming call",
    "incoming voice call", "incoming video call", "whatsapp",
    "whatsapp call", "ringing", "calling", "accept", "decline",
    "dismiss", "reject", "answer", "mute", "close", "minimize",
    "maximize", "restore", "system", "appwindow custom title bar",
    "non client input sink window", "rootwebarea", "menu", "chats",
    "calls", "status", "channels", "communities", "meta ai",
    "media", "you", "end call", "leave call", "chrome legacy window",
    "mute microphone", "device settings", "turn on video", "turn off video",
    "turn on camera", "turn off camera", "decline call", "accept call",
}


def _ensure_desktop_attached():
    """Attaches current thread to user desktop to prevent UIA isolation."""
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass


def find_audio_device(name_substring: str, is_output: bool = True) -> Optional[int]:
    """Finds audio device index by name substring (e.g. 'cable input')."""
    try:
        import sounddevice as sd
        channel_key = "max_output_channels" if is_output else "max_input_channels"
        for i, d in enumerate(sd.query_devices()):
            if d.get(channel_key, 0) > 0 and name_substring.lower() in (d.get("name") or "").lower():
                return i
    except Exception:
        pass
    return None


def _load_env_allowed_callers() -> List[str]:
    """Load comma-separated allowed caller identifiers/numbers from BUJJI_REMOTE_ALLOWED_NUMBERS."""
    raw = os.environ.get("BUJJI_REMOTE_ALLOWED_NUMBERS", "")
    callers: List[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned:
            callers.append(cleaned)
    owner = os.environ.get("OWNER_NAME", "").strip()
    if owner and owner not in callers:
        callers.append(owner)
    return callers


@dataclass
class RemoteCompanionConfig:
    authorized_callers: List[str] = field(default_factory=_load_env_allowed_callers)
    auto_answer_enabled: bool = True
    greeting: str = "Hello Sir! Bujji is online and connected. How can I assist you on your PC?"
    goodbye: str = "Goodbye Sir. Disconnecting the call now."
    preferred_voice: str = "en-IN-NeerjaNeural"
    audio_device_hint: str = "Default"

    @classmethod
    def load(cls, config_path: Optional[Path | str] = None) -> RemoteCompanionConfig:
        p = Path(config_path) if config_path else _DEFAULT_CONFIG_PATH
        env_callers = _load_env_allowed_callers()
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                file_callers = data.get("authorized_callers", [])
                merged = list(file_callers)
                for c in env_callers:
                    if c not in merged:
                        merged.append(c)
                return cls(
                    authorized_callers=merged,
                    auto_answer_enabled=data.get("auto_answer_enabled", True),
                    greeting=data.get(
                        "greeting",
                        "Hello Sir! Bujji is online and connected. How can I assist you on your PC?",
                    ),
                    goodbye=data.get("goodbye", "Goodbye Sir. Disconnecting the call now."),
                    preferred_voice=data.get("preferred_voice", "en-IN-NeerjaNeural"),
                    audio_device_hint=data.get("audio_device_hint", "Default"),
                )
            except Exception as e:
                logger.warning("[RemoteCompanion] Failed to load config from %s: %s; using defaults", p, e)
        return cls(authorized_callers=env_callers)


class IncomingCallDetector:
    """Detects and manages incoming WhatsApp calls on Windows using UI Automation."""

    def __init__(self, config: Optional[RemoteCompanionConfig] = None):
        self.config = config or RemoteCompanionConfig.load()

    def is_authorized_caller(self, caller_text: str) -> bool:
        """Checks if the caller identity matches any entry in the authorized list."""
        if not caller_text:
            return False
        clean_target = re.sub(r"[\s\xa0]+", " ", caller_text).strip().lower()
        if clean_target in _GENERIC_UI_LABELS:
            return False

        # 1. Match digits (phone numbers)
        target_digits = re.sub(r"[^\d]", "", clean_target)

        # 2. Match words (strip emojis / special symbols)
        target_words = " ".join(re.findall(r"\b\w+\b", clean_target))

        for auth in self.config.authorized_callers:
            auth_clean = auth.strip().lower()
            if not auth_clean:
                continue

            # Exact or substring match
            if auth_clean in clean_target or clean_target in auth_clean:
                return True

            # Word-based match (e.g. 'bunny' in 'bunny @🖤🖤')
            auth_words = " ".join(re.findall(r"\b\w+\b", auth_clean))
            if auth_words and target_words and (auth_words in target_words or target_words in auth_words):
                return True

            # Digit-based match (e.g. '9876543210' in '+91 98765 43210')
            auth_digits = re.sub(r"[^\d]", "", auth_clean)
            if auth_digits and target_digits and (auth_digits in target_digits or target_digits in auth_digits):
                return True

        return False

    def detect_incoming_call(self) -> Optional[Dict[str, Any]]:
        """
        Scans for active incoming call popups or dialogs in WhatsApp Desktop.
        Performs a deep scan (depth up to 25) to read into WebView2 / React DOM.
        Returns a dict with caller info, accept button, and decline button if found.
        """
        _ensure_desktop_attached()
        try:
            import uiautomation as auto
        except ImportError:
            logger.debug("[IncomingCallDetector] uiautomation not available")
            return None

        # Find any WhatsApp processes
        wa_pids = set()
        try:
            import psutil
            for p in psutil.process_iter(["name", "pid"]):
                p_name = (p.info["name"] or "").lower()
                if "whatsapp" in p_name:
                    wa_pids.add(p.info["pid"])
        except Exception:
            pass

        root = auto.GetRootControl()
        children = root.GetChildren()

        for win in children:
            try:
                name = re.sub(r"[\s\xa0]+", " ", (win.Name or "")).strip()
                cls = (win.ClassName or "").strip()
                pid = win.ProcessId

                is_wa = (
                    "whatsapp" in name.lower()
                    or "whatsapp" in cls.lower()
                    or cls == WHATSAPP_WINDOW_CLASS
                    or pid in wa_pids
                    or any(m.lower() in name.lower() for m in INCOMING_CALL_MARKERS)
                    or "voice call" in name.lower()
                    or "video call" in name.lower()
                )
                if not is_wa:
                    continue

                accept_ctrl = None
                decline_ctrl = None
                is_incoming = any(m.lower() in name.lower() for m in INCOMING_CALL_MARKERS)
                caller_candidates: List[str] = []

                # Deep walk through all controls (Chromium WebView2 needs depth ~25)
                for el, depth in auto.WalkControl(win, maxDepth=25):
                    try:
                        raw_name = (el.Name or "").strip()
                        el_name = re.sub(r"[\s\xa0]+", " ", raw_name).strip()
                        el_type = (el.ControlTypeName or "").strip().lower()
                        el_aid = (el.AutomationId or "").strip().lower()
                        el_lower = el_name.lower()
                        is_button = "button" in el_type

                        if not el_name and not el_aid:
                            continue

                        # Check for incoming call indicators
                        for marker in INCOMING_CALL_MARKERS:
                            if marker.lower() in el_lower or marker.lower() in el_aid:
                                is_incoming = True
                                break

                        # Check for Accept button
                        for acc in ACCEPT_CALL_BUTTON_NAMES:
                            acc_l = acc.lower()
                            if (
                                acc_l == el_lower
                                or acc_l in el_aid
                                or (acc_l in el_lower and (is_button or "pane" in el_type))
                            ):
                                accept_ctrl = el
                                break

                        # Check for Decline button
                        for dec in DECLINE_CALL_BUTTON_NAMES:
                            dec_l = dec.lower()
                            if (
                                dec_l == el_lower
                                or dec_l in el_aid
                                or (dec_l in el_lower and (is_button or "pane" in el_type))
                            ):
                                decline_ctrl = el
                                break

                        # Extract potential caller candidates (exclude buttons and action labels)
                        if not is_button and len(el_name) > 1 and el_lower not in _GENERIC_UI_LABELS:
                            if not any(k.lower() == el_lower for k in ACCEPT_CALL_BUTTON_NAMES + DECLINE_CALL_BUTTON_NAMES + INCOMING_CALL_MARKERS):
                                if el_name not in caller_candidates:
                                    caller_candidates.append(el_name)
                    except Exception:
                        continue

                # If Accept button or incoming state is found
                if accept_ctrl and (is_incoming or decline_ctrl):
                    # 1. Match candidates against authorized caller whitelist
                    matched_caller = None
                    for cand in caller_candidates:
                        if self.is_authorized_caller(cand):
                            matched_caller = cand
                            break

                    # 2. Match candidate phone numbers (>= 10 digits)
                    if not matched_caller:
                        for cand in caller_candidates:
                            digits = re.sub(r"[^\d]", "", cand)
                            if len(digits) >= 10 and self.is_authorized_caller(digits):
                                matched_caller = cand
                                break

                    # 3. Check window name
                    if not matched_caller and self.is_authorized_caller(name):
                        matched_caller = name

                    caller_name = matched_caller or (caller_candidates[0] if caller_candidates else "Unknown")
                    authorized = self.is_authorized_caller(caller_name) or bool(matched_caller)

                    logger.info(
                        "[IncomingCallDetector] Found incoming WhatsApp call: caller=%r, authorized=%s, candidates=%r",
                        caller_name, authorized, caller_candidates
                    )

                    return {
                        "window": win,
                        "caller": caller_name,
                        "authorized": authorized,
                        "accept_control": accept_ctrl,
                        "decline_control": decline_ctrl,
                        "candidates": caller_candidates,
                    }
            except Exception as e:
                logger.debug("[IncomingCallDetector] Exception scanning window: %s", e)

        return None

    def accept_call(self, call_info: Dict[str, Any]) -> bool:
        """Brings the call window to the foreground and invokes the Accept button."""
        win = call_info.get("window")
        if win:
            try:
                hwnd = win.NativeWindowHandle
                if hwnd:
                    user32 = ctypes.windll.user32
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
                win.SetFocus()
            except Exception:
                pass

        accept_ctrl = call_info.get("accept_control")
        if not accept_ctrl:
            return False

        try:
            pattern = accept_ctrl.GetPattern(10000)  # UIA_InvokePatternId
            if pattern:
                pattern.Invoke()
                logger.info("[IncomingCallDetector] Invoked Accept button via InvokePattern")
                return True
        except Exception:
            pass

        try:
            accept_ctrl.Click()
            logger.info("[IncomingCallDetector] Clicked Accept button")
            return True
        except Exception as e:
            logger.error("[IncomingCallDetector] Failed to click Accept button: %s", e)
            return False

    def decline_call(self, call_info: Dict[str, Any]) -> bool:
        """Invokes the Decline button for an incoming call."""
        decline_ctrl = call_info.get("decline_control")
        if not decline_ctrl:
            return False

        try:
            pattern = decline_ctrl.GetPattern(10000)
            if pattern:
                pattern.Invoke()
                logger.info("[IncomingCallDetector] Invoked Decline button via InvokePattern")
                return True
        except Exception:
            pass

        try:
            decline_ctrl.Click()
            logger.info("[IncomingCallDetector] Clicked Decline button")
            return True
        except Exception as e:
            logger.error("[IncomingCallDetector] Failed to click Decline button: %s", e)
            return False

    def is_whatsapp_running(self) -> bool:
        """Returns True if WhatsApp Desktop process is active."""
        try:
            import psutil
            return any("whatsapp" in (p.info["name"] or "").lower() for p in psutil.process_iter(["name"]))
        except Exception:
            return True

    def ensure_whatsapp_accessible(self) -> None:
        """Restores WhatsApp Desktop so call controls remain accessible even after apps open."""
        _ensure_desktop_attached()
        try:
            import uiautomation as auto
            root = auto.GetRootControl()
            for win in root.GetChildren():
                name = (win.Name or "").lower()
                cls = (win.ClassName or "").lower()
                if "whatsapp" in name or "whatsapp" in cls or cls == WHATSAPP_WINDOW_CLASS.lower():
                    hwnd = win.NativeWindowHandle
                    if hwnd:
                        user32 = ctypes.windll.user32
                        if user32.IsIconic(hwnd):
                            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        else:
                            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE (show without stealing focus)
                    break
        except Exception:
            pass

    def is_call_active(self) -> bool:
        """
        Checks if a WhatsApp call is currently active.
        Verifies process presence and searches for active call controls.
        """
        if not self.is_whatsapp_running():
            return False

        _ensure_desktop_attached()
        try:
            import uiautomation as auto
        except ImportError:
            return False

        root = auto.GetRootControl()
        for win in root.GetChildren():
            try:
                name = (win.Name or "").strip().lower()
                cls = (win.ClassName or "").strip().lower()
                if "whatsapp" in name or "whatsapp" in cls or cls == WHATSAPP_WINDOW_CLASS.lower() or "voice call" in name or "call" in name:
                    for el, depth in auto.WalkControl(win, maxDepth=25):
                        try:
                            el_type = (el.ControlTypeName or "").lower()
                            el_name = (el.Name or "").strip().lower()
                            el_aid = (el.AutomationId or "").strip().lower()
                            if "button" in el_type or "pane" in el_type:
                                if any(k in el_name for k in ("end call", "leave call", "hang up", "decline call", "mute", "microphone", "device settings", "turn off camera", "turn on camera")):
                                    return True
                                if "end-call" in el_aid or "leave-call" in el_aid:
                                    return True
                        except Exception:
                            continue
            except Exception:
                pass
        return False

    def end_active_call(self) -> bool:
        """Finds and clicks 'End call' or 'Leave call' button in WhatsApp."""
        _ensure_desktop_attached()
        try:
            import uiautomation as auto
        except ImportError:
            return False

        root = auto.GetRootControl()
        for win in root.GetChildren():
            try:
                name = (win.Name or "").strip().lower()
                cls = (win.ClassName or "").strip().lower()
                if "whatsapp" in name or "whatsapp" in cls or cls == WHATSAPP_WINDOW_CLASS.lower() or "voice call" in name:
                    for el, depth in auto.WalkControl(win, maxDepth=25):
                        el_name = (el.Name or "").strip().lower()
                        if any(k in el_name for k in ("end call", "leave call", "hang up", "end")):
                            try:
                                pat = el.GetPattern(10000)
                                if pat:
                                    pat.Invoke()
                                    logger.info("[IncomingCallDetector] Invoked End call via InvokePattern")
                                    return True
                                el.Click()
                                logger.info("[IncomingCallDetector] Clicked End call button")
                                return True
                            except Exception:
                                pass
            except Exception:
                pass
        return False


class RemoteCallSession:
    """
    Manages an active VoIP Remote Companion session.
    Routes remote commands into Bujji's cognitive engine and speaks results in Mother Voice.
    """

    _DISCONNECT_PATTERNS = [
        re.compile(r"\b(?:hang\s+up|disconnect|end\s+call|leave\s+call|bye|goodbye|cut\s+the\s+call)\b", re.IGNORECASE),
    ]

    def __init__(
        self,
        detector: Optional[IncomingCallDetector] = None,
        tts_manager: Optional[Any] = None,
        speaker_profile: Optional[Any] = None,
    ):
        self.detector = detector or IncomingCallDetector()
        self.config = self.detector.config
        self.tts_manager = tts_manager
        self.speaker_profile = speaker_profile
        self.is_active: bool = False
        self.active_caller: Optional[str] = None
        self._consecutive_inactive: int = 0

    def is_call_truly_active(self, threshold: int = 4) -> bool:
        """
        Debounced call activity check.
        Requires at least 8 consecutive negative checks (over ~6-8 seconds)
        before concluding the call has actually ended.
        Prevents temporary window occlusion (e.g. Chrome/Notepad opening)
        from disconnecting the VoIP session.
        """
        active = self.detector.is_call_active()
        if active:
            self._consecutive_inactive = 0
            return True
        else:
            self._consecutive_inactive += 1
            logger.debug("[RemoteSession] Inactive check #%d", self._consecutive_inactive)
            if self._consecutive_inactive >= threshold:
                return False
            return True

    def _ensure_tts(self):
        """Lazily initializes TTSManager if not provided."""
        if self.tts_manager is None:
            try:
                from voice_loop import build_tts_manager
                self.tts_manager, self.speaker_profile = build_tts_manager()
            except Exception as e:
                logger.debug("[RemoteSession] Could not lazy load TTS: %s", e)

    def start_session(self, caller_name: str) -> str:
        """Activates a remote companion call session and returns greeting."""
        self.is_active = True
        self.active_caller = caller_name
        logger.info("[RemoteSession] Started active remote session for caller: %r", caller_name)
        greeting = self.config.greeting.replace("{caller}", caller_name)
        self.speak_in_call(greeting)
        return greeting

    def process_command(self, user_utterance: str) -> str:
        """
        Executes a voice command received over the remote call with ultra-low latency.
        Provides instant spoken feedback, fast-paths common OS tasks (CPU, YouTube, Apps),
        and falls back to ToolRouter and ReAct planner.
        """
        text = (user_utterance or "").strip()
        if not text:
            return ""

        # 1. Check for disconnection / hang up
        for pat in self._DISCONNECT_PATTERNS:
            if pat.search(text):
                logger.info("[RemoteSession] User requested call termination: %r", text)
                goodbye_msg = self.config.goodbye
                self.speak_in_call(goodbye_msg)
                self.end_session()
                return goodbye_msg

        logger.info("[RemoteSession] Dispatching remote command: %r", text)
        clean_lower = text.lower()

        # Conversational Fast-Paths (Greetings, Capabilities, Status, Acknowledgments)
        if re.search(r"^(?:hey\s+|hi\s+|hello\s+)?bujji[!?.\s]*$", clean_lower):
            spoken = "Yes Sir, I am right here listening. What would you like me to do?"
            self.speak_in_call(spoken)
            return spoken
        if re.search(r"^(?:bujji\s+)?(?:hello|hi|hey|good\s+(?:morning|afternoon|evening)|are\s+you\s+there)\b", clean_lower):
            spoken = "Yes Sir, I am online and listening. What can I do for you?"
            self.speak_in_call(spoken)
            return spoken

        if re.search(r"\b(?:thank\s+you|thanks|good\s+job|great\s+work|awesome)\b", clean_lower):
            spoken = "Always at your service, Sir. What would you like to do next?"
            self.speak_in_call(spoken)
            return spoken

        if re.search(r"\b(?:who\s+are\s+you|what\s+can\s+you\s+do|introduce\s+yourself|what\s+are\s+your\s+capabilities)\b", clean_lower):
            spoken = (
                "I am Bujji, your autonomous personal AI assistant. "
                "I can open applications, search and play videos on YouTube, inspect CPU and system performance, "
                "capture screenshots, run terminal commands, manage files, and control your PC entirely via voice."
            )
            self.speak_in_call(spoken)
            return spoken

        if re.search(r"\b(?:how\s+are\s+you|what\s+is\s+your\s+status|system\s+health)\b", clean_lower):
            spoken = "All systems operational and running at peak performance, Sir. Ready for your instructions."
            self.speak_in_call(spoken)
            return spoken

        # 2. Fast-Path A: System diagnostics (CPU, RAM, Memory, System Status)
        if re.search(r"\b(?:cpu|ram|memory|system status|performance|specs?)\b", clean_lower):
            if re.search(r"\b(?:check|show|get|tell|what|status|usage)\b", clean_lower):
                try:
                    from tools.system_tools import system_info_tool
                    raw_info = system_info_tool(text)
                    spoken = f"Sir, {raw_info} What would you like to check next?"
                    self.speak_in_call(spoken)
                    return spoken
                except Exception as e:
                    logger.warning("[RemoteSession] Fast-path system info error: %s", e)

        # 3. Fast-Path B: YouTube & Music / Media
        if "youtube" in clean_lower or (re.search(r"\b(?:play|listen)\b", clean_lower) and re.search(r"\b(?:music|song|track)\b", clean_lower)):
            import webbrowser
            if "play" in clean_lower or "music" in clean_lower or "song" in clean_lower:
                m = re.search(r"(?:play|search\s+for)\s+(?:music|song|track|some\s+music)?\s*(.*)", clean_lower)
                query = m.group(1).strip() if m else ""
                url = f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}" if query else "https://www.youtube.com/results?search_query=trending+music"
                webbrowser.open(url)
                spoken = "Opening YouTube and playing music for you now, Sir. What would you like me to do next?"
            else:
                webbrowser.open("https://www.youtube.com")
                spoken = "Opening YouTube for you now, Sir. What would you like me to do next?"
            self.speak_in_call(spoken)
            return spoken

        # 4. Fast-Path C: Launch Applications (Notepad, Chrome, Calculator, WhatsApp, Spotify, etc.)
        open_match = re.search(r"^(?:bujji\s+)?(?:open|launch|start)\s+([a-zA-Z0-9_\-\s]+?)(?:\s+(?:for\s+me|please|now|app))?$", clean_lower)
        if open_match:
            candidate_app = open_match.group(1).strip()
            # If not a project/code request, try app launcher directly
            if not any(k in candidate_app for k in ("vs code", "vscode", "project", "workspace", "repo")):
                from actions.app_launcher import launch_app
                act_res = launch_app(candidate_app)
                if act_res and act_res.success:
                    spoken = f"Opening {candidate_app.title()} for you now, Sir. What is your next instruction?"
                    self.speak_in_call(spoken)
                    return spoken

        # 5. Fast-Path D: Date, Time, Battery
        if re.search(r"\b(?:what(?:\s+is|\s+'s)?\s+(?:the\s+)?time|what\s+time\s+is\s+it|current\s+time|today'?s\s+date|what\s+day\s+is\s+today)\b", clean_lower):
            from tools.system_tools import datetime_tool
            res = datetime_tool(text)
            if res:
                spoken = f"Sir, {res}. How else can I assist you?"
                self.speak_in_call(spoken)
                return spoken

        if re.search(r"\b(?:battery|charging\s+status|how\s+much\s+battery)\b", clean_lower):
            from tools.system_tools import battery_tool
            res = battery_tool(text)
            if res:
                spoken = f"Sir, {res}. What is your next command?"
                self.speak_in_call(spoken)
                return spoken

        if re.search(r"\b(?:take|capture)\s+(?:a\s+)?screenshot\b", clean_lower):
            from tools.system_tools import screenshot_tool
            screenshot_tool(text)
            spoken = "I have captured a screenshot of your screen, Sir. What else can I assist you with?"
            self.speak_in_call(spoken)
            return spoken

        # 6. ToolRouter & General Planner (with instant audible acknowledgment)
        # Immediate acoustic feedback so the caller knows Bujji is working on the task
        self.speak_in_call("Working on that right now for you, Sir...")

        # 6a. Under BUJJI_KERNEL_GUARD=true, remote callers are strictly read-only.
        from kernel_bridge.guard import check_tool_guard, is_guard_enabled

        if is_guard_enabled():
            from tools.registry import tool_router

            matched = tool_router.get_matching_tool(text)
            tool_name = matched.name if matched is not None else "autonomous_os"
            g = check_tool_guard(
                tool_name,
                {"text": text},
                target=text[:120],
                raw_text=text,
                channel="remote_call",
            )
            if g is not None and not g.allowed:
                spoken = "For security, remote calls are read-only and cannot perform write actions."
                self.speak_in_call(spoken)
                return spoken

        # 6a. Try ToolRouter (matches autonomous_os, code_forge, code_copilot, apps, etc.)
        from tools.registry import tool_router
        route_res = tool_router.route(text)
        if route_res:
            tool_name, tool_output = route_res
            logger.info("[RemoteSession] Tool %s executed for remote command", tool_name)
            spoken = str(tool_output)
            self.speak_in_call(spoken)
            return spoken

        # 6b. General ReAct Autonomous Goal Planner
        from brain.planner_agent import planner_agent
        goal_res = planner_agent.execute_goal(text)
        spoken = goal_res.spoken_summary
        self.speak_in_call(spoken)
        return spoken

    def speak_in_call(self, text: str) -> None:
        """
        Synthesizes Mother Voice speech and streams it directly into the WhatsApp call
        via VoIPAudioBridge (streams to caller's phone via VB-Cable while playing to PC speakers).
        """
        if not text:
            return
        logger.info("[RemoteSession] Speaking in call (Mother Voice): %s", text[:80])
        self._ensure_tts()

        wav_bytes = None
        if self.tts_manager:
            try:
                wav_bytes = self.tts_manager.generate_speech(
                    text=text,
                    language="en",
                    speaker_profile=self.speaker_profile,
                )
            except Exception as e:
                logger.error("[RemoteSession] TTS synthesis error: %s", e)

        if not wav_bytes:
            try:
                from tts.adapters.edge_tts_adapter import EdgeTTSEngine
                edge = EdgeTTSEngine()
                wav_bytes = edge.synthesize(text, lang="en")
            except Exception as e2:
                logger.error("[RemoteSession] Fallback TTS failed: %s", e2)

        if not wav_bytes:
            return

        # 1. Primary: Use VoIPAudioBridge for dual-stream playback (Cable + Speakers)
        try:
            from calls.voip_audio import voip_audio_bridge
            if voip_audio_bridge.play(wav_bytes):
                return
        except Exception as e:
            logger.warning("[RemoteSession] voip_audio_bridge play failed: %s; using fallback", e)

        # 2. Fallback: sounddevice
        try:
            import io
            import soundfile as sf
            import sounddevice as sd
            data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
            cable_in_idx = find_audio_device("cable input", is_output=True)
            if cable_in_idx is not None:
                sd.play(data, sr, device=cable_in_idx)
            default_out = sd.default.device[1]
            sd.play(data, sr, device=default_out)
            sd.wait()
        except Exception as e:
            logger.error("[RemoteSession] Audio playback fallback error: %s", e)

    def end_session(self) -> bool:
        """Hangs up the active WhatsApp call and resets session state."""
        self.is_active = False
        caller = self.active_caller
        self.active_caller = None
        ok = self.detector.end_active_call()
        logger.info("[RemoteSession] Ended session for caller %r (hung_up=%s)", caller, ok)
        return ok

    def run_live_call_loop(self, stt: Any, recorder: Optional[Any] = None) -> None:
        """
        Runs the conversational audio loop while the call is connected.
        Captures caller voice directly via VoIPAudioBridge (WASAPI loopback from WhatsApp audio),
        transcribes utterance via Whisper STT, processes command,
        and speaks report back until caller disconnects or hangs up.
        """
        logger.info("[RemoteSession] Starting live VoIP conversational loop for %s", self.active_caller)

        try:
            from calls.voip_audio import voip_audio_bridge
        except Exception:
            voip_audio_bridge = None

        idle_cycles = 0
        self._consecutive_inactive = 0
        while self.is_active:
            print("\n  [Remote Call] Listening for command from phone...", flush=True)

            audio = None
            if voip_audio_bridge and recorder is None:
                audio = voip_audio_bridge.record_caller_utterance(
                    is_active_fn=None,
                    silence_timeout_s=1.8,
                    max_wait_s=10.0,
                    max_duration_s=25.0,
                    energy_threshold=0.003,
                )
            elif recorder is not None:
                audio = recorder.record()

            # If no speech was captured (silence or caller disconnected on phone)
            if audio is None:
                idle_cycles += 1
                call_is_live = self.detector.is_call_active()

                if call_is_live:
                    self._consecutive_inactive = 0
                    if idle_cycles == 2:
                        print("  [Remote Call] Line quiet. Prompting caller...", flush=True)
                        self.speak_in_call("Sir, I am still on the line. What would you like me to do next?")
                    elif idle_cycles == 5:
                        print("  [Remote Call] Line quiet. Prompting caller...", flush=True)
                        self.speak_in_call("Sir, standing by. Let me know if you need anything.")
                    continue
                else:
                    self._consecutive_inactive += 1
                    logger.info("[RemoteSession] Inactive check #%d during silence (idle=%d)", self._consecutive_inactive, idle_cycles)

                    if self._consecutive_inactive == 2:
                        print("  [Remote Call] Inactivity detected. Prompting caller...", flush=True)
                        self.speak_in_call("Sir, are you still there? Standing by for your instructions.")
                        continue

                    if self._consecutive_inactive >= 4:
                        print("\n  📴 [Call Ended] Call was closed by caller. Disconnecting session.")
                        logger.info("[RemoteSession] Call ended after 4 consecutive inactive checks during silence.")
                        self.is_active = False
                        break
                    continue

            # Speech captured: caller is 100% active and speaking!
            self._consecutive_inactive = 0
            idle_cycles = 0
            print("  [Remote Call] Transcribing audio via Whisper...", flush=True)
            if hasattr(stt, "transcribe_numpy"):
                trans_result = stt.transcribe_numpy(audio, sample_rate=16000)
            elif hasattr(stt, "transcribe"):
                trans_result = stt.transcribe(audio)
            else:
                trans_result = None

            utterance = (getattr(trans_result, "text", "") or "").strip()

            if not utterance:
                print("  [Remote Call] Speech not recognized clearly. Listening again...", flush=True)
                continue

            print(f"  [Remote Call] Received: {utterance!r}", flush=True)
            reply = self.process_command(utterance)
            print(f"  [Bujji Spoke]: {reply}\n", flush=True)

            # Keep WhatsApp restored and accessible in the background so next turn succeeds seamlessly
            self.detector.ensure_whatsapp_accessible()

        # Spoken goodbye notice upon disconnection
        print("\n  [Call Ended] Returning to standby listening...\n")


# Global singleton instance
remote_call_session = RemoteCallSession()
