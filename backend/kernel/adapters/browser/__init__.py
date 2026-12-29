"""Playwright browser adapters (dedicated profile, untrusted research, CAPTCHA/payment handoff)."""

from kernel.adapters.browser.forms import FormDraftResult, detect_human_handoff, prepare_form_submission
from kernel.adapters.browser.research import BrowserResearchAdapter
from kernel.adapters.browser.session import BrowserProfileConfig, validate_bujji_profile_dir

__all__ = [
    "BrowserProfileConfig",
    "BrowserResearchAdapter",
    "FormDraftResult",
    "detect_human_handoff",
    "prepare_form_submission",
    "validate_bujji_profile_dir",
]
