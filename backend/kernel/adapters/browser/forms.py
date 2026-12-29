"""Browser form helper: prepares drafts safely and ALWAYS hands CAPTCHAs/payments to the user."""

from __future__ import annotations

import re
from typing import Dict, Optional

from pydantic import BaseModel, ConfigDict, Field

_CAPTCHA_RE = re.compile(
    r"\b(?:captcha|recaptcha|hcaptcha|turnstile|verify\s+you\s+are\s+human|i\s+am\s+not\s+a\s+robot)\b",
    re.IGNORECASE,
)
_PAYMENT_RE = re.compile(
    r"\b(?:checkout|pay\s+now|place\s+order|complete\s+payment|card\s+number|cvv|upi\s+pin|otp|3d\s+secure)\b",
    re.IGNORECASE,
)


class FormDraftResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str  # draft_ready | human_handoff_required
    url: str
    prepared_fields: Dict[str, str] = Field(default_factory=dict)
    handoff_reason: str = ""
    submitted: bool = False  # Forms never auto-submit without explicit approval


def detect_human_handoff(url: str, page_text: str = "") -> Optional[str]:
    """Return handoff reason if page involves CAPTCHA, anti-bot challenge, or payment/OTP."""
    haystack = f"{url}\n{page_text}"
    if _CAPTCHA_RE.search(haystack):
        return "captcha_detected"
    if _PAYMENT_RE.search(haystack):
        return "payment_or_otp_detected"
    return None


def prepare_form_submission(url: str, fields: Dict[str, str], *, page_text: str = "") -> FormDraftResult:
    """Prepare form data for review; halt immediately on CAPTCHA, OTP, or payment pages."""
    handoff = detect_human_handoff(url, page_text)
    if handoff is not None:
        return FormDraftResult(
            status="human_handoff_required",
            url=url,
            prepared_fields={},
            handoff_reason=handoff,
            submitted=False,
        )
    return FormDraftResult(
        status="draft_ready",
        url=url,
        prepared_fields={str(k): str(v) for k, v in (fields or {}).items()},
        submitted=False,
    )
