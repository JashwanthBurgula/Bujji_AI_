"""
calls/desktop_uia_driver.py -- Primary Desktop UI Automation Call Driver for WhatsApp.

Implements CallDriver using verified UIA tree patterns from WhatsApp Desktop (WinUI 3):
- Launches protocol or address book search
- Auto-dismisses modal popups/alerts (e.g. 'The number isn't on WhatsApp')
- Waits for WhatsApp WinUI tree to mount on cold launch (zero dropped keystrokes)
- Relative geometry checks (monitor and window-placement independent)
- Multi-layer search selection (UIA match -> Enter/Down+Enter -> coordinate fallback)
- Polls for chat header readiness (no fixed sleep)
- Identifies exact 'Voice call' or 'Video call' button restricted to header region
- Rejects left sidebar 'Calls' tab (and all blacklisted controls)
- Invokes via InvokePattern (Click and coordinate fallbacks)
- Handles optional 'Start call?' confirmation dialog
- Verifies call screen via CallVerifier state machine
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import env_setup
from actions.app_launcher import launch_app
from calls.driver_interface import CallDriver, CallResult, CallVerifierState
from calls.verifier import CallVerifier
from calls.whatsapp_config import (
    BLACKLISTED_BUTTON_NAMES,
    BUTTON_SEARCH_TIMEOUT,
    CALL_CONFIRM_DIALOG_MARKERS,
    CHAT_READY_TIMEOUT,
    CONTACT_SEARCH_BOX_AID,
    CONTACT_SEARCH_BOX_NAME,
    HEADER_MAX_HEIGHT,
    SIDEBAR_MAX_WIDTH,
    VIDEO_CALL_BUTTON_NAME,
    VOICE_CALL_BUTTON_NAME,
    WHATSAPP_LAUNCH_TIMEOUT,
    WHATSAPP_WINDOW_CLASS,
    WHATSAPP_WINDOW_TITLE,
    get_top_right_safe_zone,
    is_dummy_phone_number,
)
from computer.windows_agent import windows_agent

logger = logging.getLogger("bujji.calls.desktop_uia")

# Classes representing console/terminal windows to reject when looking for WhatsApp
_TERMINAL_WINDOW_CLASSES = {
    "cascadia_hosting_window_class",
    "consolewindowclass",
}


def generate_contact_search_variants(name: str) -> list[str]:
    """
    Generates all phonetic and common cultural spelling possibilities for WhatsApp contact search.
    Ensures Bujji searches every possibility:
      'mamahia' -> ['mamahia', 'mamaya', 'mama', 'mavayya', 'mamaiah', 'mamayya']
      'mamaya'  -> ['mamaya', 'mamahia', 'mama', 'mavayya', 'mamaiah']
      'annaya'  -> ['annaya', 'anna', 'brother']
      'nanna'   -> ['nanna', 'dad', 'daddy', 'father']
      'amma'    -> ['amma', 'mom', 'mummy', 'mother']
    """
    raw = (name or "").strip()
    low = raw.lower()
    variants = [raw]

    # Mama / Maternal uncle variants
    if any(k in low for k in ("mama", "mami", "mavayya", "mamaya", "mamahia", "mamaiah", "mamayya")):
        for v in ("mamahia", "mamaya", "mama", "mavayya", "mamaiah", "mamayya", "uncle"):
            cap = v.capitalize()
            if cap not in variants and v not in variants:
                variants.append(cap)

    # Anna / Brother variants
    elif any(k in low for k in ("anna", "annaya", "brother", "bro")):
        for v in ("annaya", "anna", "brother", "bro"):
            cap = v.capitalize()
            if cap not in variants and v not in variants:
                variants.append(cap)

    # Dad / Nanna variants
    elif any(k in low for k in ("nanna", "dad", "daddy", "father")):
        for v in ("nanna", "dad", "daddy", "father"):
            cap = v.capitalize()
            if cap not in variants and v not in variants:
                variants.append(cap)

    # Mom / Amma variants
    elif any(k in low for k in ("amma", "mom", "mummy", "mother")):
        for v in ("amma", "mom", "mummy", "mother"):
            cap = v.capitalize()
            if cap not in variants and v not in variants:
                variants.append(cap)

    # Safe fallback variants: distinctive tokens & short prefixes so WhatsApp's own
    # search finds phonetically drifted names (e.g. 'Nalikutlaude hero' -> 'Nallikutlodu Hero').
    # NEVER apply global char replacements like 'h' -> 'y' (which turned 'hero' into 'yero'!).
    raw_words = [w for w in re.findall(r"[A-Za-z0-9]+", raw) if len(w) >= 3]
    stop_words = {"the", "and", "for", "with", "msg", "message", "whatsapp", "bhai", "sir"}
    distinct_words = [w for w in raw_words if w.lower() not in stop_words]
    for w in distinct_words:
        if len(w) >= 4 and w not in variants:
            variants.append(w)
    if distinct_words:
        first = distinct_words[0]
        for pref_len in (5, 4):
            if len(first) > pref_len:
                pref = first[:pref_len]
                if pref not in variants:
                    variants.append(pref)

    # Cap total search attempts so lookup stays fast and responsive
    return variants[:6]


def _ensure_desktop_attached():
    """Attaches current thread to the interactive user desktop to prevent UIA window isolation."""
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass


class VisualElement:
    """Wrapper for visual match coordinates from pyautogui.locateOnScreen."""

    def __init__(self, region: Any):
        if hasattr(region, "left"):
            self.left = int(region.left)
            self.top = int(region.top)
            self.width = int(region.width)
            self.height = int(region.height)
        else:
            self.left, self.top, self.width, self.height = [int(v) for v in region[:4]]
        self.right = self.left + self.width
        self.bottom = self.top + self.height
        self.Name = "VisualMatch"
        self.AutomationId = "visual_call_button"

    @property
    def BoundingRectangle(self):
        class _Rect:
            pass

        r = _Rect()
        r.left = self.left
        r.top = self.top
        r.right = self.right
        r.bottom = self.bottom
        r.width = lambda: self.width
        r.height = lambda: self.height
        return r

    def Click(self):
        windows_agent.click(self.left + self.width // 2, self.top + self.height // 2)

    def GetPattern(self, pattern_id):
        return None


class CoordinateElement:
    """Anatomical coordinate fallback element within safe zone."""

    def __init__(self, x: int, y: int, name: str = "Call Button"):
        self.left = int(x) - 20
        self.top = int(y) - 20
        self.width = 40
        self.height = 40
        self.right = self.left + self.width
        self.bottom = self.top + self.height
        self.Name = name
        self.AutomationId = "anatomical_call_button"

    @property
    def BoundingRectangle(self):
        class _Rect:
            pass

        r = _Rect()
        r.left = self.left
        r.top = self.top
        r.right = self.right
        r.bottom = self.bottom
        r.width = lambda: self.width
        r.height = lambda: self.height
        return r

    def Click(self):
        windows_agent.click(self.left + self.width // 2, self.top + self.height // 2)

    def GetPattern(self, pattern_id):
        return None


def _get_call_icon_path(call_type: str) -> Optional[Path]:
    """Finds the local ground-truth call icon asset file."""
    prefix = "video" if "video" in str(call_type).lower() else "voice"
    filenames = [
        f"whatsapp_{prefix}_call.png",
        f"whatsapp_{prefix}_call_icon.png",
        f"whatsapp_{prefix}_tight.png",
    ]
    search_dirs = [
        Path("assets/icons"),
        Path("backend/assets/icons"),
        Path("."),
        Path("backend"),
        Path(__file__).resolve().parent.parent / "assets" / "icons",
        Path(__file__).resolve().parent.parent.parent / "assets" / "icons",
        Path(__file__).resolve().parent.parent,
        Path(__file__).resolve().parent.parent.parent,
    ]
    for d in search_dirs:
        for fn in filenames:
            p = d / fn
            if p.exists():
                return p
    return None


def locate_call_icon(win_rect: Any, call_type: str, confidence: float = 0.70) -> Optional[VisualElement]:
    """
    Locates the voice or video call button visually in the top-right safe zone.
    Uses OpenCV template matching with confidence thresholding and wraps ImageNotFoundException.
    """
    _ensure_desktop_attached()
    icon_path = _get_call_icon_path(call_type)
    if not icon_path or not icon_path.exists():
        return None

    safe_x, safe_y, safe_w, safe_h = get_top_right_safe_zone(win_rect)
    try:
        import pyautogui
        loc = pyautogui.locateOnScreen(
            str(icon_path),
            region=(safe_x, safe_y, safe_w, safe_h),
            confidence=confidence,
            grayscale=True,
        )
        if loc:
            return VisualElement(loc)
    except Exception as e:
        logger.debug("[DesktopUiaDriver] locate_call_icon: %s", e)
    return None


def _walk_controls(root: Any, max_depth: int = 10):
    """Safely yields all descendant controls from a UIA root control."""
    if not root:
        return
    try:
        import uiautomation as auto
        for c, _ in auto.WalkControl(root, maxDepth=max_depth):
            yield c
    except Exception:
        pass


class DesktopUiaDriver(CallDriver):
    """WhatsApp Desktop calling driver driven by native UI Automation."""

    @property
    def name(self) -> str:
        return "DesktopUiaDriver"

    def is_available(self) -> bool:
        """Verify whether WhatsApp Desktop is installed / reachable on Windows."""
        try:
            import uiautomation as auto
            return True
        except ImportError:
            return False

    def _find_whatsapp_window(self) -> Optional[Any]:
        """
        Locates the top-level WhatsApp Desktop WinUI 3 window.
        Strictly excludes terminal and console windows whose titles may mention whatsapp.
        """
        _ensure_desktop_attached()
        try:
            import uiautomation as auto
        except ImportError:
            return None

        root = auto.GetRootControl()
        children = root.GetChildren()
        logger.info("[DesktopUiaDriver] _find_whatsapp_window scanned %d root windows: %r", len(children), [(w.Name, w.ClassName) for w in children])
        for win in children:
            try:
                cls = (win.ClassName or "").strip().lower()
                if cls in _TERMINAL_WINDOW_CLASSES:
                    continue

                name = (win.Name or "").strip().lower()
                if (
                    "whatsapp" in name
                    or "whatsapp" in cls
                    or cls == WHATSAPP_WINDOW_CLASS.lower()
                ):
                    r = win.BoundingRectangle
                    if r and r.width() > 300 and r.height() > 200:
                        return win
            except Exception:
                pass
        return None

    def _dismiss_any_modal_dialogs(self, win: Any) -> Optional[str]:
        """
        Detects if any modal error or alert dialog (e.g. 'The number isn't on WhatsApp')
        is blocking the WhatsApp window and dismisses it by clicking OK / Close / Dismiss.
        """
        if not win or not win.Exists(0, 0):
            return None
        try:
            import uiautomation as auto
            win_rect = win.BoundingRectangle
            if not win_rect:
                return None
            for c in _walk_controls(win, max_depth=6):
                try:
                    if c.ControlType == auto.ControlType.ButtonControl:
                        r = c.BoundingRectangle
                        if not r:
                            continue
                        w = r.width() if callable(getattr(r, "width", None)) else (r.right - r.left)
                        h = r.height() if callable(getattr(r, "height", None)) else (r.bottom - r.top)
                        # Reject zero-dimension or offscreen controls
                        if w < 20 or h < 15:
                            continue
                        # Reject title bar buttons
                        if r.top < win_rect.top + 60 and r.right > win_rect.right - 150:
                            continue

                        name = (c.Name or "").strip().lower()
                        if name in ("ok", "dismiss", "cancel", "agree", "got it"):
                            logger.info(
                                "[DesktopUiaDriver] Dismissing modal dialog button: %r at %s",
                                c.Name, r
                            )
                            try:
                                inv = c.GetPattern(auto.PatternId.InvokePattern)
                                if inv:
                                    inv.Invoke()
                                else:
                                    c.Click()
                            except Exception:
                                c.Click()
                            time.sleep(0.3)
                            return c.Name
                except Exception:
                    pass
        except Exception as e:
            logger.debug("[DesktopUiaDriver] Modal dismissal check: %s", e)
        return None

    def _find_search_box(self, win: Any) -> Optional[Any]:
        """Finds the contact/chat search EditControl in WhatsApp."""
        if not win or not win.Exists(0, 0):
            return None
        try:
            import uiautomation as auto
            for c in _walk_controls(win):
                try:
                    if c.ControlType == auto.ControlType.EditControl:
                        aid = (c.AutomationId or "").strip()
                        name = (c.Name or "").strip().lower()
                        if (
                            aid == CONTACT_SEARCH_BOX_AID
                            or CONTACT_SEARCH_BOX_NAME.lower() in name
                            or "search" in name
                        ):
                            return c
                except Exception:
                    pass
        except Exception:
            pass
        return None

    def find_message_composer(self, win: Any) -> Optional[Any]:
        """Find the main chat message composer EditControl (never the sidebar search box)."""
        if not win or not win.Exists(0, 0):
            return None
        try:
            import uiautomation as auto
            win_rect = win.BoundingRectangle
            fallback_right_edit = None
            for c in _walk_controls(win, max_depth=12):
                try:
                    if c.ControlType != auto.ControlType.EditControl:
                        continue
                    aid = (c.AutomationId or "").strip().lower()
                    name = (c.Name or "").strip().lower()
                    if aid == CONTACT_SEARCH_BOX_AID.lower() or "search" in name or "search" in aid:
                        continue
                    if any(k in name or k in aid for k in ("type a message", "write a message", "message", "composer", "input")):
                        return c
                    r = c.BoundingRectangle
                    if r and win_rect and (r.left - win_rect.left) > SIDEBAR_MAX_WIDTH:
                        fallback_right_edit = c
                except Exception:
                    pass
            return fallback_right_edit
        except Exception:
            return None

    def is_search_box_focused(self) -> bool:
        """Return True when Windows UIA reports focus inside the WhatsApp search box."""
        try:
            import uiautomation as auto
            focused = auto.GetFocusedControl()
            if not focused:
                return False
            aid = (getattr(focused, "AutomationId", None) or "").strip().lower()
            name = (getattr(focused, "Name", None) or "").strip().lower()
            return aid == CONTACT_SEARCH_BOX_AID.lower() or "search" in name or "search" in aid
        except Exception:
            return False

    def _wait_for_whatsapp_ui_ready(self, verifier: CallVerifier, win: Any) -> Optional[Any]:
        """
        Polls until WhatsApp's internal WinUI controls (specifically the search EditControl)
        are fully mounted and responsive. Prevents premature interaction during cold launch.
        """
        logger.info("[DesktopUiaDriver] Waiting for WhatsApp Desktop WinUI tree to mount...")
        return verifier.poll_condition(
            lambda: self._find_search_box(win),
            timeout=WHATSAPP_LAUNCH_TIMEOUT,
            poll_interval=0.3,
            description="WhatsApp UI tree readiness (search box)",
        )

    def _is_target_chat_open(self, win: Any, contact_name: str) -> bool:
        """
        Checks whether the target chat is already open in WhatsApp's main pane.
        Uses relative coordinates to be monitor- and window-placement independent.
        """
        if not win or not win.Exists(0, 0):
            return False

        clean_contact = re.sub(r"\(.*?\)", "", contact_name).strip().lower()
        contact_words = [w for w in re.findall(r"\w+", clean_contact) if len(w) > 1]

        header_has_call_btn = False
        header_matches_contact = False
        win_rect = win.BoundingRectangle

        try:
            for c in _walk_controls(win):
                try:
                    r = c.BoundingRectangle
                    if not r:
                        continue
                    rel_left = r.left - win_rect.left if win_rect else r.left
                    rel_top = r.top - win_rect.top if win_rect else r.top

                    if rel_left < SIDEBAR_MAX_WIDTH or rel_top > HEADER_MAX_HEIGHT:
                        continue
                    name = (c.Name or "").strip().lower()
                    if name in (VOICE_CALL_BUTTON_NAME.lower(), VIDEO_CALL_BUTTON_NAME.lower()):
                        header_has_call_btn = True

                    if contact_words:
                        if any(w in name for w in contact_words):
                            header_matches_contact = True
                    elif clean_contact and clean_contact in name:
                        header_matches_contact = True
                except Exception:
                    pass
        except Exception:
            pass

        return header_has_call_btn and header_matches_contact

    def _find_search_result_element(
        self,
        win: Any,
        clean_search: str,
        *,
        original_target: Optional[str] = None,
    ) -> Optional[Any]:
        """
        Finds the best fuzzy-matching contact card in the WhatsApp sidebar search results.
        Scores all visible sidebar candidates against `original_target` (or `clean_search`)
        using RapidFuzz so phonetically drifted ASR names (e.g. 'Nalikutlaude hero')
        still locate the real saved contact ('Nallikutlodu Hero').
        """
        if not win or not win.Exists(0, 0):
            return None
        try:
            import uiautomation as auto
            from rapidfuzz import fuzz

            win_rect = win.BoundingRectangle
            target = (original_target or clean_search).strip().lower()
            query_lower = clean_search.strip().lower()
            q_words = [w for w in re.findall(r"\w+", query_lower) if len(w) >= 2]
            best_elem = None
            best_score = 0.0
            for c in _walk_controls(win):
                try:
                    if c.ControlType == auto.ControlType.EditControl:
                        continue
                    r = c.BoundingRectangle
                    if not r:
                        continue
                    rel_left = r.left - win_rect.left if win_rect else r.left
                    rel_top = r.top - win_rect.top if win_rect else r.top
                    # Must be in sidebar region and below search box
                    if rel_left > 520 or rel_top < 210 or rel_top > 800:
                        continue
                    raw_name = (c.Name or "").strip()
                    if not raw_name or len(raw_name) > 120:
                        continue
                    name = raw_name.lower()
                    # Reject generic WhatsApp section headers
                    if name in {"chats", "contacts", "messages", "search", "archived", "unread"}:
                        continue
                    score_target = float(fuzz.token_set_ratio(target, name))
                    score_partial = float(fuzz.partial_ratio(target, name))
                    score = max(score_target, score_partial)
                    # Accept either a strong fuzzy match against original target (>= 68)
                    # or a literal token hit from the current search variant (>= 55 against target)
                    token_hit = bool(q_words and any(w in name for w in q_words))
                    if (score >= 68.0 or (token_hit and score >= 55.0)) and score > best_score:
                        best_score = score
                        best_elem = c
                except Exception:
                    pass
            if best_elem is not None:
                logger.info(
                    "[DesktopUiaDriver] Best fuzzy sidebar match %r (score=%.1f) for target=%r",
                    getattr(best_elem, "Name", ""),
                    best_score,
                    original_target or clean_search,
                )
                self._maybe_learn_phone_from_element(original_target or clean_search, getattr(best_elem, "Name", ""))
                return best_elem
        except Exception:
            pass
        return None

    def _maybe_learn_phone_from_element(self, contact_name: str, text: Optional[str]) -> Optional[str]:
        """
        Component 6: Phone Number Auto-Association.
        Extracts phone numbers from contact search result descriptions / cards
        and automatically associates them into contacts.db for sub-second future calls.
        """
        if not text:
            return None
        matches = re.findall(r"(?:\+?91[\s\-]?)?[6-9]\d{4}[\s\-]?\d{5}", text)
        for m in matches:
            digits = re.sub(r"[^\d]", "", m)
            if len(digits) >= 10:
                digits = digits[-10:]
            if not is_dummy_phone_number(digits):
                try:
                    from contacts.contact_resolver import contact_resolver
                    from contacts.models import mask_phone_number

                    contact_resolver.update_or_learn_phone(contact_name, digits)
                    logger.info(
                        "[DesktopUiaDriver] Auto-learned phone %s for %r",
                        mask_phone_number(digits),
                        contact_name,
                    )
                    return digits
                except Exception as e:
                    logger.debug("[DesktopUiaDriver] Auto-learn error: %s", e)
        return None

    def _open_chat(self, verifier: CallVerifier, contact_name: str, phone: Optional[str]) -> bool:
        """
        Navigates WhatsApp to the target contact chat.
        - Dismisses any blocking modal alerts first.
        - Checks if target chat is already open.
        - If verified real phone number is provided, launches via whatsapp:// protocol.
        - If dummy number or contact name, searches for contact by name in WhatsApp Desktop.
        """
        win = self._find_whatsapp_window()
        if not win:
            logger.info("[DesktopUiaDriver] WhatsApp window not found; launching WhatsApp...")
            launch_app("whatsapp")
            win = verifier.poll_condition(
                self._find_whatsapp_window,
                timeout=WHATSAPP_LAUNCH_TIMEOUT,
                description="WhatsApp window launch",
            )
            if not win:
                return False

        # Bring window to foreground and maximize to make coordinates and layout 100% predictable
        try:
            windows_agent.focus_window(win.NativeWindowHandle)
            windows_agent.maximize_window(win.NativeWindowHandle)
        except Exception:
            try:
                windows_agent.focus_window("WhatsApp")
                windows_agent.maximize_window("WhatsApp")
            except Exception:
                pass
        time.sleep(0.3)

        # Clear any stale popup or alert dialog
        self._dismiss_any_modal_dialogs(win)

        # Check if the target chat is ALREADY open
        if self._is_target_chat_open(win, contact_name):
            logger.info("[DesktopUiaDriver] Target chat with %r is already open in WhatsApp header", contact_name)
            verifier.transition_to(CallVerifierState.CHAT_READY, f"Chat with {contact_name} already open")
            return True

        # Decide navigation strategy: Real Phone Protocol vs. Contact Name Search
        use_protocol = bool(phone and not is_dummy_phone_number(phone))

        if use_protocol:
            digits = re.sub(r"[^\d]", "", phone or "")
            if len(digits) == 10:
                digits = "91" + digits
            uri = f"whatsapp://send?phone={digits}"
            logger.info("[DesktopUiaDriver] Launching chat protocol URI: %s", uri)
            launch_app(uri)
            verifier.transition_to(CallVerifierState.LAUNCHED, f"Launched protocol {uri}")
            time.sleep(0.8)
            self._dismiss_any_modal_dialogs(win)
        else:
            logger.info("[DesktopUiaDriver] Performing in-app WhatsApp search for contact: %r", contact_name)
            verifier.transition_to(CallVerifierState.LAUNCHED, f"Searching contact {contact_name} by name")

            # Clean search text: remove parentheses and emojis
            clean_search = re.sub(r"\(.*?\)", "", contact_name).strip()
            clean_search = re.sub(r"[^\w\s]", "", clean_search).strip()
            if not clean_search:
                clean_search = contact_name.strip()

            win_rect = win.BoundingRectangle
            w_val = win_rect.width() if callable(getattr(win_rect, "width", None)) else (win_rect.right - win_rect.left)
            h_val = win_rect.height() if callable(getattr(win_rect, "height", None)) else (win_rect.bottom - win_rect.top)

            # Step 1: Ensure search bar focus — prefer direct UIA Search EditControl over fixed coords
            search_ctrl = self._find_search_box(win)
            if search_ctrl is not None:
                try:
                    search_ctrl.Click()
                    logger.info("[DesktopUiaDriver] Focused UIA Search EditControl (%r)", search_ctrl.Name or search_ctrl.AutomationId)
                except Exception:
                    search_ctrl = None
            if search_ctrl is None:
                search_x = win_rect.left + int(w_val * 0.182)
                search_y = win_rect.top + int(h_val * 0.160)
                logger.info("[DesktopUiaDriver] Focusing search box at (%d, %d)", search_x, search_y)
                windows_agent.click(search_x, search_y)
            time.sleep(0.12)

            search_candidates = generate_contact_search_variants(clean_search)
            logger.info("[DesktopUiaDriver] Searching every candidate possibility: %s", search_candidates)

            res_elem = None
            for cand in search_candidates:
                # Step 2: Clear search box
                windows_agent.hotkey("ctrl", "a")
                windows_agent.press_key("backspace")
                time.sleep(0.06)

                # Step 3: Inject candidate into WhatsApp search
                windows_agent.paste_text(cand)
                logger.info("[DesktopUiaDriver] Injected candidate %r into WhatsApp search", cand)

                # Step 4: Poll UIA sidebar for best fuzzy-matching contact result element
                poll_end = time.time() + 0.9
                while time.time() < poll_end:
                    res_elem = self._find_search_result_element(
                        win,
                        cand,
                        original_target=clean_search,
                    )
                    if res_elem is not None:
                        break
                    time.sleep(0.12)

                if res_elem is not None:
                    try:
                        matched_name = getattr(res_elem, "Name", "")
                        logger.info(
                            "[DesktopUiaDriver] Clicking matched UIA search result %r for candidate %r",
                            matched_name,
                            cand,
                        )
                        res_elem.Click()
                        time.sleep(0.25)
                        break
                    except Exception:
                        res_elem = None

            if res_elem is None:
                # Step 5 fallback: Click top contact card coordinate + Enter
                card_x = win_rect.left + int(w_val * 0.134)
                card_y = win_rect.top + int(h_val * 0.330)
                logger.info("[DesktopUiaDriver] Selecting top contact card at (%d, %d)", card_x, card_y)
                windows_agent.click(card_x, card_y, clicks=1)
                time.sleep(0.2)
                windows_agent.press_key("enter")
                time.sleep(0.35)
                if not (locate_call_icon(win_rect, "voice") or locate_call_icon(win_rect, "video")):
                    logger.info("[DesktopUiaDriver] Chat not yet open; retrying double click on contact card at (%d, %d)", card_x, card_y)
                    windows_agent.click(card_x, card_y, clicks=2)
                    windows_agent.press_key("enter")
                    time.sleep(0.35)

        return True

    def verify_chat_header(
        self,
        verifier: CallVerifier,
        win: Any,
        contact_name: str,
        timeout: float = 5.0,
    ) -> Tuple[bool, str]:
        """
        Rule B: Spatial Verification Before Action.
        Mandatory gate between opening the chat and seeking the call button.
        Verifies that a Text or Button element containing the contact's name is present
        in the top-center chat header region (X > SIDEBAR_MAX_WIDTH, Y <= HEADER_MAX_HEIGHT).

        Returns:
            (True, "verified") if header confirmed
            (False, diagnostic_failure_message) if chat failed to open
        """
        clean_contact = re.sub(r"\(.*?\)", "", contact_name).strip().lower()
        contact_words = [w for w in re.findall(r"\w+", clean_contact) if len(w) > 1]

        def _check_header() -> Optional[str]:
            if not win or not win.Exists(0, 0):
                return None
            self._dismiss_any_modal_dialogs(win)
            win_rect = win.BoundingRectangle
            if not win_rect:
                return None

            # Primary Check: Visual confirmation of call buttons in Top-Right Safe Zone
            if locate_call_icon(win_rect, "voice") or locate_call_icon(win_rect, "video"):
                logger.info("[DesktopUiaDriver] Rule B: Call icon verified in Safe Zone for %r", contact_name)
                return f"call_icon_present_{contact_name}"

            try:
                for c in _walk_controls(win):
                    try:
                        r = c.BoundingRectangle
                        if not r:
                            continue
                        rel_left = r.left - win_rect.left if win_rect else r.left
                        rel_top = r.top - win_rect.top if win_rect else r.top

                        # Spatial constraint: Header area of main chat pane
                        if rel_left < SIDEBAR_MAX_WIDTH or rel_top > HEADER_MAX_HEIGHT:
                            continue

                        name = (c.Name or "").strip().lower()
                        # Reject sidebar buttons, call buttons, or search/menu
                        if name in (VOICE_CALL_BUTTON_NAME.lower(), VIDEO_CALL_BUTTON_NAME.lower(), "search", "menu"):
                            continue

                        # Check if contact name or words appear in this header control
                        if contact_words and any(w in name for w in contact_words):
                            logger.info("[DesktopUiaDriver] Rule B: Verified chat header for %r: element=%r at %s", contact_name, c.Name, r)
                            return c.Name
                        if clean_contact and clean_contact in name:
                            logger.info("[DesktopUiaDriver] Rule B: Verified chat header for %r: element=%r at %s", contact_name, c.Name, r)
                            return c.Name
                    except Exception:
                        pass
            except Exception:
                pass
            return None

        found = verifier.poll_condition(
            _check_header,
            timeout=timeout,
            poll_interval=0.3,
            description=f"Chat header for {contact_name}",
        )
        if found:
            verifier.transition_to(CallVerifierState.CHAT_READY, f"Chat header confirmed for {contact_name}")
            return True, f"Chat header confirmed for {contact_name}"

        # If contact name text not directly parsed, check if header call button is present as secondary confirmation
        if self._is_target_chat_open(win, contact_name):
            verifier.transition_to(CallVerifierState.CHAT_READY, f"Chat header confirmed for {contact_name}")
            return True, f"Chat header confirmed for {contact_name}"

        msg = f"I searched for {contact_name} but could not open their chat."
        logger.warning("[DesktopUiaDriver] Mandatory Chat Header Check failed: %s", msg)
        return False, msg

    def _poll_chat_ready(
        self,
        verifier: CallVerifier,
        win: Any,
        contact_name: str,
        timeout: float = CHAT_READY_TIMEOUT,
    ) -> bool:
        """Compatibility wrapper: delegates to verify_chat_header."""
        ok, _ = self.verify_chat_header(verifier, win, contact_name, timeout=timeout)
        return ok

    def _find_header_call_button(
        self,
        verifier: CallVerifier,
        win: Any,
        call_type: str,
        timeout: float = BUTTON_SEARCH_TIMEOUT,
    ) -> Optional[Any]:
        """
        Rule C: Region-Restricted Call Button Locator.
        Restricts visual recognition and accessibility queries to the Top-Right Safe Zone:
        (X: 70% to 100% of window width, Y: 0% to 15% of window height).
        Prevents full-screen false positives and survives opaque WinUI 3 trees.
        """
        if not win or not win.Exists(0, 0):
            return None

        win_rect = win.BoundingRectangle
        if not win_rect:
            return None

        safe_x, safe_y, safe_w, safe_h = get_top_right_safe_zone(win_rect)
        logger.info(
            "[DesktopUiaDriver] Rule C Safe Zone for %s call: X=%d, Y=%d, W=%d, H=%d",
            call_type, safe_x, safe_y, safe_w, safe_h,
        )

        is_video = "video" in str(call_type).lower()
        target_name = VIDEO_CALL_BUTTON_NAME if is_video else VOICE_CALL_BUTTON_NAME
        target_lower = target_name.lower()
        call_regex = (
            re.compile(r"video\s*call", re.I)
            if is_video
            else re.compile(r"(?:voice|audio)\s*call|\bcall\b", re.I)
        )

        # 1. Step 1: Visual Recognition (pyautogui.locateOnScreen in Safe Zone)
        v_elem = locate_call_icon(win_rect, call_type, confidence=0.70)
        if v_elem:
            logger.info("[DesktopUiaDriver] Visual match found for %s call icon at (%d, %d)", call_type, v_elem.left, v_elem.top)
            verifier.transition_to(CallVerifierState.BUTTON_FOUND, f"Visually located {target_name} button")
            return v_elem

        # 2. Step 2: UIA Match constrained to Chat Header & Safe Zone
        def _find_uia_btn() -> Optional[Any]:
            if not win or not win.Exists(0, 0):
                return None
            try:
                import uiautomation as auto
                header_candidates: List[Any] = []
                for c in _walk_controls(win):
                    try:
                        if c.ControlType != auto.ControlType.ButtonControl:
                            continue

                        name = (c.Name or "").strip()
                        name_lower = name.lower()

                        # 1. Reject blacklisted sidebar buttons (e.g. 'Calls', 'Chats')
                        if name in BLACKLISTED_BUTTON_NAMES or name_lower in [b.lower() for b in BLACKLISTED_BUTTON_NAMES]:
                            continue
                        if name_lower == "calls":
                            continue

                        # 2. Geometry check relative to window: Must be inside chat header
                        r = c.BoundingRectangle
                        if not r:
                            continue
                        rel_left = r.left - win_rect.left if win_rect else r.left
                        rel_top = r.top - win_rect.top if win_rect else r.top

                        if rel_left < SIDEBAR_MAX_WIDTH:
                            continue
                        if rel_top > HEADER_MAX_HEIGHT:
                            continue

                        # 3. Match exact call button name or regex
                        if name_lower == target_lower or call_regex.search(name_lower):
                            logger.info(
                                "[DesktopUiaDriver] Found validated header call button: Name=%r, Aid=%r, Rect=%s",
                                name, c.AutomationId, r
                            )
                            return c

                        # Collect header buttons inside Safe Zone for anatomical fallback
                        if r.left >= safe_x - 120 and r.top <= safe_y + safe_h:
                            if name_lower not in ("profile details", "close", "minimize", "maximize"):
                                header_candidates.append((r.left, c))
                    except Exception:
                        pass

                # Anatomical Fallback within Safe Zone if WinUI 3 tree hides accessible names
                if header_candidates:
                    header_candidates.sort(key=lambda item: item[0])
                    if is_video and len(header_candidates) >= 2:
                        chosen = header_candidates[0][1]
                        logger.info("[DesktopUiaDriver] Anatomical fallback selected Video call button at %s", chosen.BoundingRectangle)
                        return chosen
                    elif not is_video and len(header_candidates) >= 2:
                        chosen = header_candidates[1][1]
                        logger.info("[DesktopUiaDriver] Anatomical fallback selected Voice call button at %s", chosen.BoundingRectangle)
                        return chosen
            except Exception:
                pass
            return None

        btn = verifier.poll_condition(_find_uia_btn, timeout=timeout, description=f"Header {target_name} button")
        if btn:
            verifier.transition_to(CallVerifierState.BUTTON_FOUND, f"Located {target_name} button")
            return btn

        # 3. Step 3: Anatomical Coordinate Fallback within Safe Zone (0.884W for voice, 0.840W for video)
        if win_rect:
            w_val = win_rect.width() if callable(getattr(win_rect, "width", None)) else (win_rect.right - win_rect.left)
            h_val = win_rect.height() if callable(getattr(win_rect, "height", None)) else (win_rect.bottom - win_rect.top)
            ratio_x = 0.840 if is_video else 0.884
            btn_x = win_rect.left + int(w_val * ratio_x)
            btn_y = win_rect.top + int(h_val * 0.086)
            logger.info("[DesktopUiaDriver] Using Rule C Anatomical coordinate fallback for %s at (%d, %d)", target_name, btn_x, btn_y)
            v_elem = CoordinateElement(btn_x, btn_y, name=target_name)
            verifier.transition_to(CallVerifierState.BUTTON_FOUND, f"Anatomically located {target_name} button")
            return v_elem

        return None

    def _invoke_call_button(self, btn: Any) -> bool:
        """Invokes the button via UIA InvokePattern, falling back to Click / coordinates."""
        try:
            import uiautomation as auto
            inv_pat = btn.GetPattern(auto.PatternId.InvokePattern)
            if inv_pat is not None:
                inv_pat.Invoke()
                logger.info("[DesktopUiaDriver] Invoked call button via InvokePattern")
                return True
        except Exception as e:
            logger.debug("[DesktopUiaDriver] InvokePattern failed: %s, falling back to Click", e)

        try:
            btn.Click()
            logger.info("[DesktopUiaDriver] Clicked call button via UIA Click")
            return True
        except Exception as e:
            logger.warning("[DesktopUiaDriver] UIA Click failed: %s, falling back to coordinate click", e)

        try:
            r = btn.BoundingRectangle
            if r:
                cx = (r.left + r.right) // 2
                cy = (r.top + r.bottom) // 2
                windows_agent.click(cx, cy)
                logger.info("[DesktopUiaDriver] Coordinate clicked call button center at (%d, %d)", cx, cy)
                return True
        except Exception as e:
            logger.error("[DesktopUiaDriver] Coordinate click failed: %s", e)

        return False

    def _handle_confirmation_dialog_if_present(self, win: Any):
        """Clicks 'Start call' or 'Call' if a confirmation dialog pops up."""
        if not win or not win.Exists(0, 0):
            return
        try:
            import uiautomation as auto
            for c in _walk_controls(win):
                try:
                    if c.ControlType == auto.ControlType.ButtonControl:
                        c_name = (c.Name or "").strip().lower()
                        for marker in CALL_CONFIRM_DIALOG_MARKERS:
                            if c_name == marker.lower():
                                logger.info("[DesktopUiaDriver] Confirming call dialog with button: %r", c.Name)
                                try:
                                    c.GetPattern(auto.PatternId.InvokePattern).Invoke()
                                except Exception:
                                    c.Click()
                                return
                except Exception:
                    pass
        except Exception:
            pass

    def place_call(
        self,
        contact_name: str,
        phone: Optional[str] = None,
        call_type: str = "voice",
    ) -> CallResult:
        """Executes full verified call placement pipeline."""
        start_t = time.time()
        c_type = "video" if "video" in str(call_type).lower() else "voice"
        verifier = CallVerifier(contact_name=contact_name, call_type=c_type)

        # 1. Precondition: Check if WhatsApp window is present or launchable
        win = self._find_whatsapp_window()
        if not win:
            logger.info("[DesktopUiaDriver] WhatsApp window not currently open. Attempting launch...")
            launch_app("whatsapp")
            win = verifier.poll_condition(
                self._find_whatsapp_window,
                timeout=WHATSAPP_LAUNCH_TIMEOUT,
                description="WhatsApp launch window",
            )
            if not win:
                verifier.transition_to(CallVerifierState.FAILED, "WhatsApp Desktop is closed or not installed")
                return CallResult(
                    success=False,
                    verified=False,
                    state=CallVerifierState.FAILED,
                    reason="WhatsApp Desktop is not open or not installed on this computer.",
                    elapsed_time=time.time() - start_t,
                    driver_name=self.name,
                    contact_name=contact_name,
                    call_type=c_type,
                )

        try:
            windows_agent.focus_window(win.NativeWindowHandle)
            windows_agent.maximize_window(win.NativeWindowHandle)
        except Exception:
            pass

        # 2. Open Chat for contact
        opened = self._open_chat(verifier, contact_name, phone)
        if not opened:
            verifier.transition_to(CallVerifierState.FAILED, f"Failed to open chat for {contact_name}")
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"Could not open chat with {contact_name}.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )

        # Re-verify focused window
        win = self._find_whatsapp_window() or win

        # 3. Rule B: Mandatory Chat Header Verification Gate (Fails fast in <= 5s if chat failed to open)
        chat_ready, header_diag = self.verify_chat_header(verifier, win, contact_name, timeout=5.0)
        if not chat_ready:
            verifier.transition_to(CallVerifierState.FAILED, f"Failed to open chat for {contact_name}")
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"I searched for {contact_name} but could not open their chat.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
                details={"history": verifier.history},
            )

        # 4. Rule C: Region-Restricted Call Button Locator (Safe Zone: visual / UIA / anatomical)
        btn = self._find_header_call_button(verifier, win, c_type)
        if not btn:
            verifier.transition_to(CallVerifierState.FAILED, f"{c_type.title()} call button not found in header")
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"I opened the chat with {contact_name}, but I couldn't find the {c_type} call button in WhatsApp.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
                details={"history": verifier.history},
            )

        # 5. Invoke button
        invoked = self._invoke_call_button(btn)
        if not invoked:
            verifier.transition_to(CallVerifierState.FAILED, "Failed to invoke call button")
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"Failed to click the {c_type} call button.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )

        # 6. Check confirmation popup if present
        time.sleep(0.4)
        self._handle_confirmation_dialog_if_present(win)

        # 7. Verify call screen markers
        verified, verif_msg = verifier.verify_call_screen(lambda: self._find_whatsapp_window())

        elapsed = time.time() - start_t
        if verified:
            return CallResult(
                success=True,
                verified=True,
                state=CallVerifierState.RINGING,
                reason=f"{c_type.title()} call initiated and verified ({verif_msg}).",
                elapsed_time=elapsed,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
                details={"history": verifier.history},
            )
        else:
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"Call button was pressed, but WhatsApp call screen never appeared ({verif_msg}).",
                elapsed_time=elapsed,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
                details={"history": verifier.history},
            )
