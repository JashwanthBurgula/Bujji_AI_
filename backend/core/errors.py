"""
backend/core/errors.py -- Typed Structured Error Hierarchy for Bujji.

Every failure state maps to strongly-typed exceptions inheriting from BujjiError,
containing an error code, technical message, bilingual spoken messages (EN/TE),
recoverable flag, and execution details.
"""
from __future__ import annotations

import logging
from enum import Enum
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class ErrorCode(str, Enum):
    TOOL_NOT_FOUND = "TOOL_NOT_FOUND"
    INVALID_ARGUMENTS = "INVALID_ARGUMENTS"
    CONFIRMATION_TIMEOUT = "CONFIRMATION_TIMEOUT"
    CONFIRMATION_DENIED = "CONFIRMATION_DENIED"
    CONTACT_NOT_FOUND = "CONTACT_NOT_FOUND"
    CONTACT_AMBIGUOUS = "CONTACT_AMBIGUOUS"
    AMBIGUOUS_CONTACT = "AMBIGUOUS_CONTACT"
    CONTACT_SUGGESTION = "CONTACT_SUGGESTION"
    APPLICATION_NOT_FOUND = "APPLICATION_NOT_FOUND"
    BROWSER_NOT_RUNNING = "BROWSER_NOT_RUNNING"
    DOM_CHANGED = "DOM_CHANGED"
    WHATSAPP_SEND_FAILED = "WHATSAPP_SEND_FAILED"
    SELECTOR_NOT_FOUND = "SELECTOR_NOT_FOUND"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    VERIFICATION_INCONCLUSIVE = "VERIFICATION_INCONCLUSIVE"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    SECURITY_VIOLATION = "SECURITY_VIOLATION"
    ACTION_TIMEOUT = "ACTION_TIMEOUT"
    UNEXPECTED_ERROR = "UNEXPECTED_ERROR"


DEFAULT_SPOKEN_MESSAGES: Dict[ErrorCode, Dict[str, str]] = {
    ErrorCode.TOOL_NOT_FOUND: {
        "en": "I cannot perform that action yet.",
        "te": "Aa pani ippude cheyyalenu.",
    },
    ErrorCode.INVALID_ARGUMENTS: {
        "en": "Command details were incomplete or invalid.",
        "te": "Aadesham vivaraalu saripoledhu.",
    },
    ErrorCode.CONFIRMATION_TIMEOUT: {
        "en": "Confirmation timed out. Action cancelled.",
        "te": "Samayam minchindi. Action raddhayindi.",
    },
    ErrorCode.CONFIRMATION_DENIED: {
        "en": "Action cancelled.",
        "te": "Action raddhayindi.",
    },
    ErrorCode.CONTACT_NOT_FOUND: {
        "en": "I could not find that contact in your address book.",
        "te": "Mee contacts lo aa peru kanipinchaledu.",
    },
    ErrorCode.CONTACT_AMBIGUOUS: {
        "en": "I found multiple contacts with that name. Which one should I message?",
        "te": "Aa peru tho chaala contacts unnaayi. Evariki message pampali?",
    },
    ErrorCode.AMBIGUOUS_CONTACT: {
        "en": "I found multiple contacts with that name. Which one should I message?",
        "te": "Aa peru tho chaala contacts unnaayi. Evariki message pampali?",
    },
    ErrorCode.CONTACT_SUGGESTION: {
        "en": "Did you mean {name}?",
        "te": "Mee uddhesham {name} aa?",
    },
    ErrorCode.APPLICATION_NOT_FOUND: {
        "en": "Could not find that application.",
        "te": "Aa application dorakaledu.",
    },
    ErrorCode.BROWSER_NOT_RUNNING: {
        "en": "Browser is not running.",
        "te": "Browser nadavadam ledu.",
    },
    ErrorCode.DOM_CHANGED: {
        "en": "The page layout changed. Cannot proceed safely.",
        "te": "Page maarindi. Mundhuku vellalenu.",
    },
    ErrorCode.WHATSAPP_SEND_FAILED: {
        "en": "Could not send the WhatsApp message.",
        "te": "WhatsApp sandhesham pampaleka poyanu.",
    },
    ErrorCode.SELECTOR_NOT_FOUND: {
        "en": "Could not locate the requested button on the page.",
        "te": "Page lo button kanipinchaledu.",
    },
    ErrorCode.VERIFICATION_FAILED: {
        "en": "Action verification failed. Please check manually.",
        "te": "Pani sarigga jaragaledu. Choosukondi.",
    },
    ErrorCode.VERIFICATION_INCONCLUSIVE: {
        "en": "Action completed, but outcome confirmation was inconclusive.",
        "te": "Pani aipoindi, kani confirmation sarigga raledu.",
    },
    ErrorCode.MODEL_UNAVAILABLE: {
        "en": "AI model is currently unavailable.",
        "te": "AI model ippudu andubatuloledu.",
    },
    ErrorCode.SECURITY_VIOLATION: {
        "en": "Action blocked by safety policy.",
        "te": "Safety policy valla ee action aapesanu.",
    },
    ErrorCode.ACTION_TIMEOUT: {
        "en": "The action timed out.",
        "te": "Pani cheyadam aalasyamayindi.",
    },
    ErrorCode.UNEXPECTED_ERROR: {
        "en": "An unexpected error occurred.",
        "te": "Edho samasya vachindi.",
    },
}


class BujjiError(Exception):
    """Base exception for all typed errors in Bujji."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        recoverable: bool = False,
        details: Optional[Dict[str, Any]] = None,
        spoken_message: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recoverable = recoverable
        self.details = details or {}
        self.spoken_message = spoken_message or DEFAULT_SPOKEN_MESSAGES.get(code, {
            "en": message,
            "te": message,
        })

    def get_spoken_message(self, language: str = "en") -> str:
        """Get the localized short spoken message for TTS."""
        lang_key = "te" if language.lower().startswith("te") else "en"
        return self.spoken_message.get(lang_key, self.spoken_message.get("en", self.message))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code.value,
            "message": self.message,
            "recoverable": self.recoverable,
            "details": self.details,
            "spoken_message": self.spoken_message,
        }


# Specific exception subclasses

class ToolNotFoundError(BujjiError):
    def __init__(self, message: str = "Tool not found", **kwargs):
        super().__init__(ErrorCode.TOOL_NOT_FOUND, message, recoverable=False, **kwargs)

class InvalidArgumentsError(BujjiError):
    def __init__(self, message: str = "Invalid arguments", **kwargs):
        super().__init__(ErrorCode.INVALID_ARGUMENTS, message, recoverable=True, **kwargs)

class ConfirmationTimeoutError(BujjiError):
    def __init__(self, message: str = "Confirmation timed out", **kwargs):
        super().__init__(ErrorCode.CONFIRMATION_TIMEOUT, message, recoverable=True, **kwargs)

class ConfirmationDeniedError(BujjiError):
    def __init__(self, message: str = "Confirmation denied", **kwargs):
        super().__init__(ErrorCode.CONFIRMATION_DENIED, message, recoverable=False, **kwargs)

class ContactNotFoundError(BujjiError):
    def __init__(self, message: str = "Contact not found", **kwargs):
        super().__init__(ErrorCode.CONTACT_NOT_FOUND, message, recoverable=True, **kwargs)

class ContactAmbiguousError(BujjiError):
    def __init__(self, message: str = "Multiple contacts matched", **kwargs):
        super().__init__(ErrorCode.AMBIGUOUS_CONTACT, message, recoverable=True, **kwargs)

AmbiguousContactError = ContactAmbiguousError

class ApplicationNotFoundError(BujjiError):
    def __init__(self, message: str = "Application not found", **kwargs):
        super().__init__(ErrorCode.APPLICATION_NOT_FOUND, message, recoverable=False, **kwargs)

class BrowserNotRunningError(BujjiError):
    def __init__(self, message: str = "Browser not running", **kwargs):
        super().__init__(ErrorCode.BROWSER_NOT_RUNNING, message, recoverable=True, **kwargs)

class DomChangedError(BujjiError):
    def __init__(self, message: str = "Page layout changed", **kwargs):
        super().__init__(ErrorCode.DOM_CHANGED, message, recoverable=False, **kwargs)

DOMChangedError = DomChangedError

class WhatsAppSendFailedError(BujjiError):
    def __init__(self, message: str = "WhatsApp send failed", **kwargs):
        super().__init__(ErrorCode.WHATSAPP_SEND_FAILED, message, recoverable=True, **kwargs)

class SelectorNotFoundError(BujjiError):
    def __init__(self, message: str = "Selector not found", **kwargs):
        super().__init__(ErrorCode.SELECTOR_NOT_FOUND, message, recoverable=False, **kwargs)

class VerificationFailedError(BujjiError):
    def __init__(self, message: str = "Verification failed", **kwargs):
        super().__init__(ErrorCode.VERIFICATION_FAILED, message, recoverable=False, **kwargs)

class VerificationInconclusiveError(BujjiError):
    def __init__(self, message: str = "Verification inconclusive", **kwargs):
        super().__init__(ErrorCode.VERIFICATION_INCONCLUSIVE, message, recoverable=True, **kwargs)

class ModelUnavailableError(BujjiError):
    def __init__(self, message: str = "Model service unavailable", **kwargs):
        super().__init__(ErrorCode.MODEL_UNAVAILABLE, message, recoverable=True, **kwargs)

class SecurityViolationError(BujjiError):
    def __init__(self, message: str = "Action blocked by security policy", **kwargs):
        super().__init__(ErrorCode.SECURITY_VIOLATION, message, recoverable=False, **kwargs)

class ActionTimeoutError(BujjiError):
    def __init__(self, message: str = "Action timed out", **kwargs):
        super().__init__(ErrorCode.ACTION_TIMEOUT, message, recoverable=True, **kwargs)

class UnexpectedError(BujjiError):
    def __init__(self, message: str = "Unexpected internal error", **kwargs):
        super().__init__(ErrorCode.UNEXPECTED_ERROR, message, recoverable=False, **kwargs)


def convert_exception_to_error(exc: Exception, context: Optional[Dict[str, Any]] = None) -> BujjiError:
    """
    Convert any generic Python Exception into a strongly-typed BujjiError
    to ensure the main loop never crashes on unhandled errors.
    """
    if isinstance(exc, BujjiError):
        return exc

    msg = str(exc) or type(exc).__name__
    details = {
        "original_type": type(exc).__name__,
        "context": context or {},
    }

    if isinstance(exc, TimeoutError):
        return ActionTimeoutError(message=f"Operation timed out: {msg}", details=details)
    elif isinstance(exc, FileNotFoundError):
        return ApplicationNotFoundError(message=f"Target file or binary not found: {msg}", details=details)
    elif isinstance(exc, PermissionError):
        return SecurityViolationError(message=f"System permission denied: {msg}", details=details)

    return UnexpectedError(message=f"Internal error: {msg}", details=details)
