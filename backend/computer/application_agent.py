"""
computer/application_agent.py -- Native application automation workflows.

Automates high-level tasks inside installed Windows desktop applications:
  - WhatsApp Desktop: messaging and calls for any contact via UIA / Desktop protocols
  - VS Code: opening project directories and files
  - Chrome / Edge: web automation workflows
"""
from __future__ import annotations

import logging
import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import env_setup
from actions.app_launcher import launch_app
from computer.windows_agent import windows_agent
from contacts.contact_resolver import contact_resolver
from contacts.models import mask_phone_number

logger = logging.getLogger("bujji.computer.app")


class ApplicationAgent:
    """Specialized application automation workflows."""

    @staticmethod
    def _clean_recipient_query(raw: str) -> str:
        """Strip conversational filler, titles, ASR slips, and channel keywords from recipient name."""
        from brain.wake_normalizer import canonicalize_asr_text
        q = canonicalize_asr_text(raw or "")
        # Remove polite command prefixes
        q = re.sub(
            r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:make\s+(?:a\s+)?call\s+to|call\s+to|call|message\s+to|message|send\s+(?:a\s+)?(?:message\s+)?to)\s+",
            "",
            q,
            flags=re.I,
        ).strip()
        # Remove relationship/social prefixes like "my friend ", "friend ", "brother ", "bro "
        q = re.sub(
            r"^(?:my\s+)?(?:friend|best\s+friend|bro|brother|sis|sister|colleague|cousin|uncle|aunty|boss|contact|person)\s+",
            "",
            q,
            flags=re.I,
        ).strip()
        # Remove trailing whatsapp channel mention
        q = re.sub(
            r"\s+(?:on|with|via|in|through)\s+whatsapp(?:\s+(?:voice|video))?.*$",
            "",
            q,
            flags=re.I,
        ).strip()
        return q or raw

    def _ensure_whatsapp_foreground(self, timeout_s: float = 5.0) -> Optional[dict]:
        """Launch/wake WhatsApp Desktop and wait until its window is visible and focused."""
        wa_win = windows_agent.find_window("WhatsApp")
        if not wa_win:
            launch_app("whatsapp")
            deadline = time.time() + min(2.5, timeout_s)
            while time.time() < deadline:
                wa_win = windows_agent.find_window("WhatsApp")
                if wa_win:
                    break
                time.sleep(0.2)

        # WinUI3 WhatsApp.Root can stay minimized to tray with MainWindowHandle=0; AppX launch wakes it.
        if not wa_win:
            try:
                import subprocess
                subprocess.Popen(
                    ["explorer.exe", r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                deadline = time.time() + max(1.5, timeout_s - 2.5)
                while time.time() < deadline:
                    wa_win = windows_agent.find_window("WhatsApp")
                    if wa_win:
                        break
                    time.sleep(0.25)
            except Exception as e:
                logger.debug("[WhatsAppAgent] AppX wake fallback skipped: %s", e)

        if wa_win and wa_win.get("hwnd"):
            windows_agent.focus_window(wa_win["hwnd"])
            time.sleep(0.25)
        else:
            windows_agent.focus_window("WhatsApp")
            time.sleep(0.2)
            wa_win = windows_agent.find_window("WhatsApp")
        return wa_win

    def _open_whatsapp_chat(self, recipient_query: str, prefilled_text: str = "") -> Tuple[bool, str, str]:
        """
        Opens WhatsApp chat for either a raw phone number, a recognized contact,
        or any arbitrary contact in the user's WhatsApp address book.
        Returns: (success, contact_name, digits_phone)
        """
        from calls.whatsapp_config import is_dummy_phone_number

        clean_recip = self._clean_recipient_query(recipient_query)
        raw_recip = clean_recip or (recipient_query or "").strip()

        # 1. Check if recipient contains a direct phone number
        phone_match = re.search(r"(\+?\d[\d\s\-]{7,}\d)", raw_recip)
        if phone_match:
            digits = re.sub(r"[^\d]", "", phone_match.group(1))
            if len(digits) == 10:
                digits = "91" + digits
            if not is_dummy_phone_number(digits):
                logger.info("[WhatsAppAgent] Detected direct phone number: %s", mask_phone_number(digits))
                encoded = urllib.parse.quote(prefilled_text) if prefilled_text else ""
                uri = f"whatsapp://send?phone={digits}&text={encoded}" if encoded else f"whatsapp://send?phone={digits}"
                launch_app(uri)
                deadline = time.time() + 3.5
                wa_win = None
                while time.time() < deadline:
                    wa_win = windows_agent.find_window("WhatsApp")
                    if wa_win:
                        break
                    time.sleep(0.2)
                if not wa_win:
                    logger.warning("[WhatsAppAgent] WhatsApp window did not appear for direct phone launch.")
                    return False, digits, digits
                if wa_win.get("hwnd"):
                    windows_agent.focus_window(wa_win["hwnd"])
                else:
                    windows_agent.focus_window("WhatsApp")
                time.sleep(0.4)
                return True, digits, digits

        # 2. Check if contact is known in contact_resolver (ignore placeholder/dummy phone numbers!)
        res = contact_resolver.resolve(raw_recip)
        if res.resolved and res.contact:
            contact_name = res.contact.canonical_name
            phone = res.contact.phone or ""
            if is_dummy_phone_number(phone):
                logger.info("[WhatsAppAgent] Ignoring dummy phone %s for %r; using UIA contact search", mask_phone_number(phone), contact_name)
                phone = ""
        else:
            contact_name = raw_recip
            phone = ""

        digits_phone = re.sub(r"[^\d]", "", phone) if phone else ""
        # If valid real phone number present, use direct protocol launch
        if digits_phone and len(digits_phone) >= 10 and not is_dummy_phone_number(digits_phone):
            encoded = urllib.parse.quote(prefilled_text) if prefilled_text else ""
            uri = f"whatsapp://send?phone={digits_phone}&text={encoded}" if encoded else f"whatsapp://send?phone={digits_phone}"
            logger.info("[WhatsAppAgent] Protocol launch to %s (prefilled=%s)", mask_phone_number(digits_phone), bool(prefilled_text))
            launch_app(uri)
            deadline = time.time() + 3.5
            found_win = None
            while time.time() < deadline:
                found_win = windows_agent.find_window("WhatsApp")
                if found_win:
                    break
                time.sleep(0.2)
            if not found_win:
                logger.warning("[WhatsAppAgent] WhatsApp window did not appear after protocol launch.")
                return False, contact_name, digits_phone
            windows_agent.focus_window("WhatsApp")
            time.sleep(0.4)
            return True, contact_name, digits_phone

        # 3. Universal address book search in WhatsApp Desktop UI (fail-closed: header MUST verify)
        logger.info("[WhatsAppAgent] Opening WhatsApp Desktop to search contact: %r", contact_name)
        wa_win = self._ensure_whatsapp_foreground(timeout_s=5.0)
        if not wa_win:
            logger.warning("[WhatsAppAgent] WhatsApp window did not appear.")
            return False, contact_name, ""

        # Try UIA-guided search & mandatory chat header verification via real DesktopUiaDriver API
        uia_verified = False
        try:
            from calls.desktop_uia_driver import DesktopUiaDriver
            from calls.verifier import CallVerifier
            driver = DesktopUiaDriver()
            verifier = CallVerifier(contact_name=contact_name, call_type="message")
            wa_ctrl = driver._find_whatsapp_window()
            if wa_ctrl is not None:
                driver._dismiss_any_modal_dialogs(wa_ctrl)
                if driver._open_chat(verifier, contact_name, phone=None):
                    hdr_ok, _ = driver.verify_chat_header(verifier, wa_ctrl, contact_name, timeout=3.0)
                    if hdr_ok:
                        uia_verified = True
                    else:
                        logger.warning("[WhatsAppAgent] Chat header did not match %r; aborting without sending.", contact_name)
                        windows_agent.press_key("escape")
                        return False, contact_name, digits_phone
        except Exception as e_uia:
            logger.warning("[WhatsAppAgent] UIA chat verification unavailable: %s", e_uia)

        if not uia_verified:
            logger.warning("[WhatsAppAgent] Refusing blind keyboard send for %r because chat could not be verified.", contact_name)
            windows_agent.press_key("escape")
            return False, contact_name, digits_phone

        return True, contact_name, digits_phone

    def _trigger_whatsapp_call(self, c_type: str = "voice") -> bool:
        """
        Triggers Voice or Video Call in WhatsApp Desktop via:
        1. UIA direct button element invocation (WinUI 3 Appx)
        2. Direct coordinate click in the active chat header
        3. Keyboard shortcuts (Ctrl+Shift+C / Ctrl+Shift+V)
        """
        is_video = ("video" in str(c_type).lower())
        logger.info("[WhatsAppAgent] Triggering %s call in WhatsApp...", "video" if is_video else "voice")

        wa_win = windows_agent.find_window("WhatsApp")
        hwnd = wa_win.get("hwnd") if wa_win else None
        if hwnd:
            windows_agent.focus_window(hwnd)
            time.sleep(0.5)

        called = False

        # 1. UI Automation direct button invocation (WinUI 3 Store WhatsApp)
        try:
            import uiautomation as auto
            wa_ctrl = None
            if isinstance(hwnd, int) and hwnd > 0:
                try:
                    wa_ctrl = auto.ControlFromHandle(hwnd)
                except Exception:
                    wa_ctrl = None
            if not wa_ctrl or not wa_ctrl.Exists(0, 0):
                wa_ctrl = auto.WindowControl(searchDepth=3, SubName="WhatsApp")

            if wa_ctrl and wa_ctrl.Exists(1, 0):
                pattern = r"(?i).*(?:video\s*call|start\s*video).*" if is_video else r"(?i).*(?:voice\s*call|audio\s*call|start\s*voice|call).*"
                target_aids = ["VideoCallButton", "VideoCall", "Video"] if is_video else ["VoiceCallButton", "AudioCallButton", "CallButton", "VoiceCall", "Audio", "Call"]

                btn = None
                # Check 1: RegexName search
                try:
                    candidate = auto.ButtonControl(searchFromControl=wa_ctrl, searchDepth=25, RegexName=pattern)
                    if candidate.Exists(0.6, 0):
                        btn = candidate
                except Exception:
                    pass

                # Check 2: AutomationId search
                if not btn:
                    for aid in target_aids:
                        try:
                            candidate = auto.ButtonControl(searchFromControl=wa_ctrl, searchDepth=25, AutomationId=aid)
                            if candidate.Exists(0.3, 0):
                                btn = candidate
                                break
                        except Exception:
                            pass

                # Check 3: Walk descendants for button control
                if not btn:
                    try:
                        for c, _ in auto.WalkControl(wa_ctrl, maxDepth=10):
                            if c.ControlType in (auto.ControlType.ButtonControl, auto.ControlType.SplitButtonControl):
                                c_name = (c.Name or "").strip().lower()
                                c_aid = (c.AutomationId or "").strip()
                                if is_video:
                                    if "video" in c_name or "video" in c_aid.lower():
                                        btn = c
                                        break
                                else:
                                    if any(w in c_name for w in ("voice", "audio", "call")) or any(w in c_aid.lower() for w in ("voice", "audio", "call")):
                                        btn = c
                                        break
                    except Exception:
                        pass

                if btn:
                    logger.info("[WhatsAppAgent] UIA found call button: Name=%r, Aid=%r, Rect=%s",
                                btn.Name, btn.AutomationId, btn.BoundingRectangle)
                    try:
                        btn.GetInvokePattern().Invoke()
                        logger.info("[WhatsAppAgent] UIA invoked call button via InvokePattern")
                        called = True
                    except Exception:
                        btn.Click()
                        logger.info("[WhatsAppAgent] UIA clicked call button via Click")
                        called = True
        except Exception as e_uia:
            logger.warning("[WhatsAppAgent] UIA call button search error: %s", e_uia)

        # 2. Coordinate Click Fallback (Header phone/video icon)
        if not called and isinstance(hwnd, int) and hwnd > 0:
            try:
                rect = windows_agent.get_window_rect(hwnd)
                if rect and isinstance(rect, dict) and rect.get("width", 0) > 200:
                    r = rect
                    # In WhatsApp Desktop WinUI 3, icons are positioned in the top right header:
                    # Voice Call: approx (right - 115px, top + 65px)
                    # Video Call: approx (right - 155px, top + 65px)
                    btn_x = (r["right"] - 155) if is_video else (r["right"] - 115)
                    btn_y = r["top"] + 65
                    if btn_x > r["left"] and btn_y < r["bottom"]:
                        logger.info("[WhatsAppAgent] Coordinate clicking %s call button at (%d, %d)",
                                    "video" if is_video else "voice", btn_x, btn_y)
                        windows_agent.click(btn_x, btn_y)
                        called = True
            except Exception as e_coord:
                logger.warning("[WhatsAppAgent] Coordinate click fallback error: %s", e_coord)

        # 3. Desktop Hotkey dispatch (legacy WhatsApp Electron / Web fallback)
        if is_video:
            windows_agent.hotkey("ctrl", "shift", "v")
            logger.info("[WhatsAppAgent] Dispatched Ctrl+Shift+V for Video Call")
        else:
            windows_agent.hotkey("ctrl", "shift", "c")
            logger.info("[WhatsAppAgent] Dispatched Ctrl+Shift+C for Voice Call")

        return True

    def send_whatsapp_message(self, recipient_query: str, message: str) -> Dict[str, Any]:
        """
        End-to-end WhatsApp messaging workflow:
        1. Resolve recipient -> phone or contact name (searches full WhatsApp address book)
        2. Clean message text
        3. Open chat and verify we are NOT still focused inside WhatsApp Search
        4. Focus message composer explicitly, paste message, and send
        """
        raw_msg = (message or "").strip()
        clean_msg = re.sub(r"^(?:(?:bujji|buzzy|buji|boogie)[, ]+)?(?:send|message)\s+", "", raw_msg, flags=re.I).strip()
        clean_msg = re.sub(r"^(?:a|an|the)\s+", "", clean_msg, flags=re.I).strip()
        if re.search(r"\bmessage\b", clean_msg, flags=re.I):
            c = re.sub(r"\s*\bmessage\b\s*", " ", clean_msg, flags=re.I).strip()
            if c:
                clean_msg = c
        if not clean_msg or clean_msg.lower() in ("message", "a message", "the message"):
            clean_msg = "Hello"

        logger.info("[WhatsAppAgent] Initiating message to %r (len=%d)", recipient_query, len(clean_msg))
        # Fail-closed fuzzy contact check BEFORE opening WhatsApp (never blind-send, never waste 22s typing typo!)
        try:
            fuzzy_res = contact_resolver.resolve(recipient_query)
            if fuzzy_res.status == "ambiguous" and fuzzy_res.candidates:
                cand_names = [c.canonical_name for c in fuzzy_res.candidates[:3]]
                prompt = fuzzy_res.clarification_question or (
                    f"Did you mean {cand_names[0]}? Please confirm before I send."
                )
                logger.info(
                    "[WhatsAppAgent] Ambiguous/fuzzy recipient %r -> asking confirmation (%d candidates).",
                    recipient_query,
                    len(cand_names),
                )
                return {
                    "success": False,
                    "status": "needs_confirmation",
                    "contact": cand_names[0],
                    "candidates": cand_names,
                    "phone": cand_names[0],
                    "message": prompt,
                    "verified": False,
                }
        except Exception as _f_err:
            logger.debug("[WhatsAppAgent] Pre-check contact_resolver skipped: %s", _f_err)

        # Do NOT prefill ?text= AND paste via clipboard (prevents duplicate double-send!)
        ok, contact_name, digits_phone = self._open_whatsapp_chat(recipient_query, prefilled_text="")
        if not ok:
            return {
                "success": False,
                "status": "failed",
                "contact": contact_name,
                "phone": mask_phone_number(digits_phone) if digits_phone else contact_name,
                "message": f"I couldn't verify the WhatsApp chat for {contact_name}, so I didn't send the message.",
                "verified": False,
            }

        # Verify focused window/chat header matches intended recipient & composer is focused before pressing Enter!
        composer_focused = False
        chat_verified = False
        search_trapped = False
        uia_window_seen = False
        try:
            from calls.desktop_uia_driver import DesktopUiaDriver
            from calls.verifier import CallVerifier
            driver = DesktopUiaDriver()
            wa_ctrl = driver._find_whatsapp_window()
            if wa_ctrl is not None:
                uia_window_seen = True
                driver._dismiss_any_modal_dialogs(wa_ctrl)
                verifier = CallVerifier(contact_name=contact_name, call_type="message")
                if hasattr(driver, "verify_chat_header"):
                    hdr_ok, _ = driver.verify_chat_header(verifier, wa_ctrl, contact_name, timeout=2.0)
                    chat_verified = bool(hdr_ok)
                composer = driver.find_message_composer(wa_ctrl)
                if composer is not None:
                    composer.Click()
                    composer_focused = True
                    time.sleep(0.1)
                elif chat_verified and hasattr(wa_ctrl, "BoundingRectangle"):
                    # WhatsApp WinUI/WebView2 often hides the message composer from UIA EditControl scan.
                    # Only when chat_verified=True, click the bottom-right composer safe zone inside the chat pane
                    # and verify focus did NOT stay trapped in the sidebar Search box.
                    wr = wa_ctrl.BoundingRectangle
                    if wr:
                        w_val = wr.width() if callable(getattr(wr, "width", None)) else (wr.right - wr.left)
                        h_val = wr.height() if callable(getattr(wr, "height", None)) else (wr.bottom - wr.top)
                        if w_val > 400 and h_val > 300:
                            cx = int(wr.left + w_val * 0.62)
                            cy = int(wr.top + h_val * 0.92)
                            logger.info(
                                "[WhatsAppAgent] Composer UIA node hidden; clicking verified chat-pane safe zone (%d, %d)",
                                cx,
                                cy,
                            )
                            windows_agent.click(cx, cy)
                            time.sleep(0.12)
                            if not driver.is_search_box_focused():
                                composer_focused = True
                if not composer_focused and driver.is_search_box_focused():
                    search_trapped = True
        except Exception as e_verify:
            logger.warning("[WhatsAppAgent] Pre-send UIA verification error: %s", e_verify)

        if search_trapped:
            logger.error("[WhatsAppAgent] Aborting send for %r: focus remained inside WhatsApp Search box!", contact_name)
            windows_agent.press_key("escape")
            return {
                "success": False,
                "status": "failed",
                "contact": contact_name,
                "phone": mask_phone_number(digits_phone) if digits_phone else contact_name,
                "message": f"I couldn't select the chat for {contact_name}, so I didn't send the message.",
                "verified": False,
            }

        # If UIA observed WhatsApp, require BOTH verified header and focused composer before pressing Enter.
        if uia_window_seen and (not chat_verified or not composer_focused):
            logger.error(
                "[WhatsAppAgent] Aborting blind send for %r (header_verified=%s, composer_focused=%s).",
                contact_name,
                chat_verified,
                composer_focused,
            )
            return {
                "success": False,
                "status": "failed",
                "contact": contact_name,
                "phone": mask_phone_number(digits_phone) if digits_phone else contact_name,
                "message": f"I couldn't confirm the active chat for {contact_name}, so I stopped before sending.",
                "verified": False,
            }

        # Without a UIA window, only allow explicit direct phone-protocol launches where WhatsApp is visible.
        if not uia_window_seen and not digits_phone:
            logger.error("[WhatsAppAgent] Aborting send for %r: WhatsApp UIA window not verified.", contact_name)
            return {
                "success": False,
                "status": "failed",
                "contact": contact_name,
                "phone": contact_name,
                "message": f"I couldn't verify the WhatsApp window for {contact_name}, so I didn't send the message.",
                "verified": False,
            }

        if not composer_focused:
            time.sleep(0.12)

        # Paste message via clipboard (fast and reliable)
        try:
            import pyperclip
            pyperclip.copy(clean_msg)
            windows_agent.hotkey("ctrl", "v")
            time.sleep(0.15)
        except Exception:
            windows_agent.type_text(clean_msg)
            time.sleep(0.1)

        # Send message
        windows_agent.press_key("enter")
        logger.info("[WhatsAppAgent] Dispatched Enter key to send message to %r (len=%d)", contact_name, len(clean_msg))

        time.sleep(0.3)
        is_active = windows_agent.find_window("WhatsApp") is not None
        is_verified = bool(is_active and chat_verified)

        return {
            "success": bool(is_active),
            "status": "sent" if is_verified else ("sent_unverified" if is_active else "unverified"),
            "contact": contact_name,
            "phone": mask_phone_number(digits_phone) if digits_phone else contact_name,
            "message": f"Message sent to {contact_name}." if is_verified else (
                f"Sent to {contact_name}, though delivery wasn't fully verified." if is_active
                else f"Could not confirm WhatsApp message to {contact_name}."
            ),
            "verified": is_verified,
        }

    def make_whatsapp_call(self, recipient_query: str, call_type: str = "voice") -> Dict[str, Any]:
        """
        Initiates a WhatsApp voice or video call via CallPlanner + DesktopUiaDriver + Verifier.
        Returns verified status, state, reason, and honest spoken message.
        """
        from calls.planner import call_planner

        c_type = "video" if "video" in str(call_type).lower() else "voice"
        clean_recip = self._clean_recipient_query(recipient_query)
        logger.info("[WhatsAppAgent] Initiating WhatsApp %s call for %r", c_type, clean_recip)

        # Check contact resolver for phone / canonical name
        res = contact_resolver.resolve(clean_recip)
        if res.resolved and res.contact:
            contact_name = res.contact.canonical_name
            phone = res.contact.phone
        else:
            contact_name = clean_recip
            phone = None

        spoken_msg, call_res = call_planner.execute_call(
            contact_name=contact_name,
            phone=phone,
            call_type=c_type,
        )

        return {
            "success": call_res.success,
            "verified": call_res.verified,
            "status": call_res.state.value,
            "contact": contact_name,
            "call_type": call_res.call_type,
            "reason": call_res.reason,
            "message": spoken_msg,
            "details": call_res.to_dict(),
        }

    def open_vscode_project(self, project_path: Optional[str] = None) -> Dict[str, Any]:
        """Launch VS Code focused on a project path."""
        target = project_path or str(env_setup.BUJJI_DATA.parent)
        p = Path(target).resolve()
        if not p.exists():
            return {"success": False, "error": f"Path '{target}' does not exist"}

        logger.info("[AppAgent] Opening VS Code for %s", p)
        res = launch_app(f'code.exe "{p}"')
        return {"success": res.success, "message": f"Opened VS Code at {p.name}"}


# Global singleton
application_agent = ApplicationAgent()
