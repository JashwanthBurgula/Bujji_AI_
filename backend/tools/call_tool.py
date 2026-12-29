"""
tools/call_tool.py -- Dedicated WhatsApp Voice & Video Calling Tool.

Routes call requests ahead of generic messaging in ToolRouter:
  Voice -> STT -> CallIntentParser -> ContactResolver -> CallPlanner -> CallDriver -> Verifier -> HonestReporter -> TTS
"""
from __future__ import annotations

import logging
from typing import Optional

from calls.honest_reporter import format_honest_call_report
from calls.intent_parser import parse_call_intent
from calls.planner import call_planner
from calls.whatsapp_config import CONFIRM_BEFORE_CALL, is_dummy_phone_number
from contacts.contact_resolver import contact_resolver

logger = logging.getLogger("bujji.tools.call_tool")


def call_tool_handler(user_text: str) -> Optional[str]:
    """
    Handles dedicated call intents.
    Returns spoken output string, or None if the utterance is not a call command.
    """
    raw = (user_text or "").strip()
    intent = parse_call_intent(raw)
    if not intent:
        return None

    call_type = intent["call_type"]
    target = intent["target"]
    logger.info("[CallTool] Matched call intent: type=%s, target=%r", call_type, target)

    # 1. Resolve contact
    res = contact_resolver.resolve(target)
    if not res.resolved:
        if res.status == "ambiguous" and res.clarification_question:
            logger.info("[CallTool] Ambiguous contact for %r: %s", target, res.clarification_question)
            return res.clarification_question
        # Check if target is a phone number or can be searched live in WhatsApp
        digits = "".join(ch for ch in target if ch.isdigit())
        if len(digits) >= 10:
            contact_name = target
            phone = target
        else:
            # Contact not found in local address book; allow Desktop search or report not found
            contact_name = target
            phone = None
    else:
        contact_name = res.contact.canonical_name
        phone = res.contact.phone

    # Check for placeholder/dummy numbers in address book
    if is_dummy_phone_number(phone):
        logger.info("[CallTool] Phone %r for %r is placeholder/dummy; using WhatsApp in-app search", phone, contact_name)
        phone = None

    # Check if utterance provided an explicit phone number to associate/call
    raw_digits = "".join(ch for ch in raw if ch.isdigit())
    if len(raw_digits) >= 10 and not is_dummy_phone_number(raw_digits):
        phone = raw_digits
        if contact_name and not contact_name.isdigit():
            try:
                from contacts.models import mask_phone_number

                contact_resolver.update_or_learn_phone(contact_name, raw_digits)
                logger.info(
                    "[CallTool] Learned phone %s for contact %r",
                    mask_phone_number(raw_digits),
                    contact_name,
                )
            except Exception as e:
                logger.debug("[CallTool] Error learning phone: %s", e)

    # 2. Confirmation step (if enabled by config flag and not an exact match skip)
    if CONFIRM_BEFORE_CALL and res.match_type != "canonical":
        action_name = "Video call" if call_type == "video" else "Voice call"
        return f"{action_name} {contact_name} on WhatsApp?"

    # 3. Plan and execute verified call
    spoken, call_res = call_planner.execute_call(
        contact_name=contact_name,
        phone=phone,
        call_type=call_type,
    )

    logger.info("[CallTool] Call execution completed: success=%s, verified=%s, reason=%r",
                call_res.success, call_res.verified, call_res.reason)
    return spoken
