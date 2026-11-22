"""
backend/security/confirmation.py -- Voice Confirmation Gate & Echo Suppression.

Enforces the voice confirmation contract: single-sentence prompts (<= 15 words),
spoken yes/no evaluation, configurable phrases in English and Telugu,
keyboard fallback (y/n prompt on stdin / Enter=yes, Esc=no),
fail-safe timeout cancellation (timeout strictly means NO), and acoustic echo suppression.
"""
from __future__ import annotations

import contextlib
import json
import logging
import pathlib
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Generator, Optional, Set

logger = logging.getLogger(__name__)

# Default affirmative responses (English and Telugu)
DEFAULT_AFFIRMATIVE: Set[str] = {
    "yes", "confirm", "proceed", "sure", "okay", "ok", "yes please",
    "sare", "avunu", "ha", "cheyyi", "alage", "avunandi", "sare cheyyandi", "sare bro"
}

# Default negative responses (English and Telugu)
DEFAULT_NEGATIVE: Set[str] = {
    "no", "cancel", "abort", "stop", "dont", "don't",
    "oddu", "vaddu", "raddhu", "aapu", "vaddandi", "aapandi"
}

AFFIRMATIVE_RESPONSES: Set[str] = set(DEFAULT_AFFIRMATIVE)
NEGATIVE_RESPONSES: Set[str] = set(DEFAULT_NEGATIVE)


def load_confirmation_phrases(config_path: Optional[Path | str] = None) -> None:
    """Loads affirmative and negative phrases from config/confirmation_phrases.json if available."""
    global AFFIRMATIVE_RESPONSES, NEGATIVE_RESPONSES
    if config_path is None:
        root_dir = Path(__file__).resolve().parent.parent.parent
        config_path = root_dir / "config" / "confirmation_phrases.json"
    else:
        config_path = Path(config_path)

    if config_path.is_file():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            aff = data.get("affirmative", [])
            neg = data.get("negative", [])
            if aff:
                AFFIRMATIVE_RESPONSES = set(s.strip().lower() for s in aff)
            if neg:
                NEGATIVE_RESPONSES = set(s.strip().lower() for s in neg)
            logger.info("Loaded confirmation phrases: %d affirmative, %d negative",
                        len(AFFIRMATIVE_RESPONSES), len(NEGATIVE_RESPONSES))
        except Exception as e:
            logger.warning("Failed to load confirmation phrases from %s: %s", config_path, e)


# Initialize phrase sets from configuration file on module load
load_confirmation_phrases()


# Global thread-safe state for acoustic echo suppression
_echo_suppression_lock = threading.Lock()
_is_tts_speaking: bool = False


def is_tts_active() -> bool:
    """Returns True if Bujji's TTS engine is currently outputting audio."""
    with _echo_suppression_lock:
        return _is_tts_speaking


@contextlib.contextmanager
def echo_suppression() -> Generator[None, None, None]:
    """
    Context manager that marks TTS as actively speaking.
    Audio recorders check `is_tts_active()` to mute/discard microphone buffers
    during playback to prevent feedback loops.
    """
    global _is_tts_speaking
    with _echo_suppression_lock:
        _is_tts_speaking = True
    try:
        yield
    finally:
        with _echo_suppression_lock:
            _is_tts_speaking = False


@dataclass
class ConfirmationRequest:
    """Structured request for user confirmation before executing an action."""
    action: str
    target: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)
    prompt: str = ""
    timeout_seconds: float = 5.0


@dataclass
class ConfirmationResult:
    """Outcome of user confirmation check."""
    confirmed: bool
    response_type: str = "default"  # "voice", "keyboard", "timeout", "default"
    raw_response: Optional[str] = None
    reason: Optional[str] = None


class VoiceConfirmationGate:
    """Manages confirmation prompt generation and user response evaluation."""

    def __init__(self, timeout_seconds: float = 5.0, max_words: int = 15) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_words = max_words

    def format_confirmation_prompt(
        self,
        action: str,
        target: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Formats a single short sentence prompt (<= 15 words): '<Action>. Confirm?'"""
        details = details or {}
        target_str = f" {target}" if target else ""

        if action == "whatsapp_send_message":
            prompt = f"Send message to{target_str} on WhatsApp. Confirm?"
        elif action == "initiate_call":
            prompt = f"Call{target_str} on WhatsApp. Confirm?"
        elif action == "type_chat_prompt":
            service = details.get("service", target or "AI chat")
            prompt = f"Type prompt into {service}. Confirm?"
        elif action == "type_ide_prompt":
            prompt = "Type prompt into Antigravity. Confirm?"
        elif action == "submit_ide_prompt":
            prompt = "Submit prompt in Antigravity. Confirm?"
        elif action == "submit_chat_prompt":
            service = details.get("service", target or "AI chat")
            prompt = f"Submit prompt to {service}. Confirm?"
        elif action == "delete_file":
            prompt = f"Delete file{target_str}. Confirm?"
        elif action == "git_reset":
            prompt = "Reset git changes. Confirm?"
        elif action == "execute_shell_script":
            prompt = f"Execute shell script{target_str}. Confirm?"
        else:
            clean_action = action.replace("_", " ").capitalize()
            prompt = f"{clean_action}{target_str}. Confirm?"

        # Enforce maximum word count constraint
        words = prompt.split()
        if len(words) > self.max_words:
            prompt = " ".join(words[:self.max_words - 1]) + ". Confirm?"

        return prompt

    def evaluate_spoken_response(self, utterance: Optional[str]) -> bool:
        """
        Evaluates spoken utterance.
        Returns True ONLY if an affirmative token is recognized.
        Defaults strictly to False (cancel) on silence, unrecognised input, or negative tokens.
        """
        if not utterance:
            logger.info("Confirmation gate: Silence/None received. Defaulting to CANCEL.")
            return False

        clean = utterance.strip().lower()
        clean = clean.rstrip(".?!,")

        # Check for explicit affirmative tokens
        for token in AFFIRMATIVE_RESPONSES:
            if clean == token or clean.startswith(f"{token} ") or clean.endswith(f" {token}"):
                logger.info("Confirmation gate: Affirmative response '%s' matched '%s'", clean, token)
                return True

        # Check for explicit negative tokens
        for token in NEGATIVE_RESPONSES:
            if clean == token or clean.startswith(f"{token} ") or clean.endswith(f" {token}"):
                logger.info("Confirmation gate: Negative response '%s' matched '%s'. Action cancelled.", clean, token)
                return False

        logger.info("Confirmation gate: Unrecognized response '%s'. Defaulting to CANCEL.", clean)
        return False

    def evaluate_keyboard_response(self, key_name: str) -> bool:
        """
        Keyboard fallback:
        - 'y', 'yes', 'enter', 'return' -> True
        - 'n', 'no', 'esc', 'escape' -> False
        - Anything else -> False
        """
        k = key_name.strip().lower()
        if k in ("y", "yes", "enter", "return", "1"):
            return True
        elif k in ("n", "no", "esc", "escape", "0"):
            return False
        return False

    def request_confirmation(
        self,
        request: ConfirmationRequest,
        voice_callback: Optional[Callable[[], Optional[str]]] = None,
        keyboard_input_func: Optional[Callable[[str], str]] = None,
        use_keyboard_fallback: bool = False,
    ) -> ConfirmationResult:
        """
        Executes confirmation with timeout:
        - Generates prompt if not present.
        - Calls voice callback; if timeout / None returned, evaluates keyboard fallback or fails safe (NO).
        - Timeout strictly means NO.
        """
        prompt = request.prompt or self.format_confirmation_prompt(request.action, request.target, request.details)

        # 1. Try voice callback if provided
        if voice_callback is not None:
            try:
                spoken = voice_callback()
                if spoken is not None:
                    confirmed = self.evaluate_spoken_response(spoken)
                    return ConfirmationResult(
                        confirmed=confirmed,
                        response_type="voice",
                        raw_response=spoken,
                        reason="Confirmed by voice" if confirmed else "Denied by voice",
                    )
            except Exception as e:
                logger.warning("Voice confirmation error: %s", e)

        # 2. Keyboard fallback if requested or voice failed
        if use_keyboard_fallback and keyboard_input_func is not None:
            try:
                raw_key = keyboard_input_func(f"{prompt} [y/N]: ")
                confirmed = self.evaluate_keyboard_response(raw_key)
                return ConfirmationResult(
                    confirmed=confirmed,
                    response_type="keyboard",
                    raw_response=raw_key,
                    reason="Confirmed via keyboard" if confirmed else "Denied via keyboard",
                )
            except Exception as e:
                logger.warning("Keyboard confirmation error: %s", e)

        # 3. Timeout or unhandled: Fail safe (timeout strictly means NO)
        return ConfirmationResult(
            confirmed=False,
            response_type="timeout",
            reason="Confirmation timed out or received no response. Defaulting to NO.",
        )
