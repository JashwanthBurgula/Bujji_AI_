"""
calls/honest_reporter.py -- Truthful outcome formulation for Bujji voice responses.

Enforces the core rule:
Bujji speaks ONLY verified outcomes.
- Success: "Calling <name> on WhatsApp..." (or "Starting video call with <name>...")
- Failure: A precise, helpful explanation of what actually went wrong:
  - WhatsApp not installed / closed
  - Not logged in
  - Contact not on WhatsApp
  - Chat header call button not found
  - Call screen never appeared (e.g. call dropped/rejected/network failure)
"""
from __future__ import annotations

from calls.driver_interface import CallResult, CallVerifierState


def format_honest_call_report(result: CallResult) -> str:
    """Formats the honest, verified spoken response for Bujji."""
    name = result.contact_name or "your contact"
    is_video = "video" in result.call_type.lower()
    call_label = "video call" if is_video else "voice call"

    # Only report success if state is confirmed RINGING or verified=True
    if result.success and result.verified:
        if is_video:
            return f"Starting video call with {name} on WhatsApp."
        return f"Calling {name} on WhatsApp..."

    # Failure handling based on state and diagnosis
    reason = (result.reason or "").lower()

    if (
        "is closed" in reason
        or "not installed" in reason
        or "not running" in reason
        or "window is not open" in reason
        or "closed or not installed" in reason
        or "not open or not installed" in reason
    ):
        return "WhatsApp Desktop is closed or not installed. Please open WhatsApp and make sure you are logged in."

    if "not logged in" in reason:
        return "WhatsApp is open, but you are not logged in. Please scan the QR code to log into WhatsApp."

    if "could not open" in reason or "couldn't open" in reason or "searched for" in reason or "chat did not open" in reason or "not on whatsapp" in reason:
        return f"I searched for {name} but couldn't open their chat. Please check if they are on WhatsApp."

    if "could not find the" in reason or "couldn't find the" in reason or "button not found" in reason or "button is not available" in reason or "can't see the call button" in reason:
        return f"I opened the chat with {name}, but I couldn't find the {call_label} button in WhatsApp."

    if "call screen never appeared" in reason:
        return f"I clicked the {call_label} button, but the WhatsApp call screen never appeared."

    # Generic truthful fallback
    return f"I could not place the {call_label} to {name}. {result.reason}"
