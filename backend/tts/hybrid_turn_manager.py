"""
tts/hybrid_turn_manager.py — Hybrid turn-taking and asynchronous audio delivery.

Implements responsive Mother Voice turn-taking:
1. Plays instant (<30ms) local Mother Voice acknowledgements from the pre-rendered
   phrase bank for non-trivial turns, avoiding dead air.
2. Synthesizes full dynamic Mother Voice responses asynchronously in the background.
3. Guarantees no audio overlap between acknowledgement and final response.
4. Prevents duplicate playback and discards stale audio on interruption/cancellation.
5. Zero remote network calls, zero EdgeTTS runtime usage.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from typing import Callable, Optional

import sounddevice as sd
import soundfile as sf

from tts.phrase_bank import phrase_bank

logger = logging.getLogger(__name__)


class HybridTurnManager:
    """Coordinates local acknowledgement playback and asynchronous final response synthesis."""

    # Trivial or instant commands that should NOT have acknowledgement filler
    TRIVIAL_TOOLS = {
        "time", "current_time", "date", "current_date", "datetime", "time_and_date",
        "stop", "cancel", "mute", "unmute",
        "volume", "volume_up", "volume_down", "volume_set",
        "battery", "system_info", "calculator",
        "greeting",
        "clipboard",
        "action_engine", "open_app", "open_url", "media", "browser",
        "system_actions", "device_control",
        "confirm_test",
        "confirmation_cancel", "confirmation_timeout",
    }

    def __init__(
        self,
        phrase_bank_instance=None,
        echo_suppressor=None,
        player_func: Optional[Callable[[bytes], None]] = None,
    ):
        self._phrase_bank = phrase_bank_instance or phrase_bank
        self._echo_suppressor = echo_suppressor
        self._custom_player = player_func

        self._lock = threading.RLock()
        self._current_ack_thread: Optional[threading.Thread] = None
        self._ack_playback_done = threading.Event()
        self._ack_playback_done.set()  # Initially not playing

        self._cancel_token = threading.Event()
        self._turn_in_progress = False

    def should_acknowledge(
        self,
        user_text: str,
        tool_name: Optional[str] = None,
        is_confirmation: bool = False,
    ) -> bool:
        """Determine whether an acknowledgement should be spoken for this turn.

        Trivial/instant commands do not need filler. Longer queries, LLM calls,
        or complex tools benefit from an immediate maternal acknowledgement.
        """
        if is_confirmation:
            return False

        if tool_name and tool_name.lower() in self.TRIVIAL_TOOLS:
            return False

        clean_text = (user_text or "").strip().lower()
        if clean_text in ("stop", "cancel", "quiet", "silence", "aapu", "vaddu"):
            return False

        # Instant local queries or commands should not receive acknowledgement filler
        import re
        if any(re.search(pat, clean_text) for pat in [
            r"\bwhat time\b", r"\bcurrent time\b", r"\bwhat is the time\b",
            r"\btoday'?s date\b", r"\bwhat is today\b", r"\bcurrent date\b",
            r"\bbattery\b", r"\bhow much battery\b",
            r"\b(?:open|launch|start|run)\b",
            r"\b(?:play|pause|mute|unmute)\b",
            r"\bvolume\b", r"\bturn (?:up|down)\b",
            r"\bscreenshot\b", r"\block (?:pc|screen|computer)\b",
        ]):
            return False

        # If phrase bank has no phrases, cannot acknowledge
        if not self._phrase_bank.is_available:
            return False

        return True

    def get_contextual_response(
        self,
        text: str,
        language: str = "en",
    ) -> Optional[tuple[str, bytes]]:
        """Check phrase bank for an instant maternal conversational response."""
        if not self._phrase_bank.is_available:
            return None
        return self._phrase_bank.get_contextual_response(text, language=language)

    def is_acknowledging(self) -> bool:
        """Return True if an acknowledgement audio is currently playing."""
        return not self._ack_playback_done.is_set()

    def play_acknowledgement(
        self,
        language: str,
        is_working: bool = True,
    ) -> bool:
        """Play an immediate local acknowledgement phrase in the background.

        Returns True if an acknowledgement was queued/played, False otherwise.
        """
        wav_bytes = self._phrase_bank.get_acknowledgement(
            language=language,
            is_working=is_working,
        )
        if not wav_bytes:
            return False

        with self._lock:
            self._cancel_token.clear()
            self._ack_playback_done.clear()

            def _play():
                try:
                    self._play_wav_interruptible(wav_bytes)
                finally:
                    self._ack_playback_done.set()

            self._current_ack_thread = threading.Thread(
                target=_play,
                name="bujji-ack-playback",
                daemon=True,
            )
            self._current_ack_thread.start()
            return True

    def play_repeat_prompt(self, language: str) -> bool:
        """Play a local prompt asking user to repeat."""
        wav_bytes = self._phrase_bank.get_repeat_prompt(language=language)
        if not wav_bytes:
            return False
        self._play_wav_interruptible(wav_bytes)
        return True

    def play_confirmation(self, language: str) -> bool:
        """Play a local brief confirmation phrase."""
        wav_bytes = self._phrase_bank.get_confirmation(language=language)
        if not wav_bytes:
            return False
        self._play_wav_interruptible(wav_bytes)
        return True

    def deliver_final_response(
        self,
        wav_bytes: bytes,
        wait_for_ack_timeout: float = 8.0,
    ) -> bool:
        """Deliver the final synthesized Mother Voice response.

        Guarantees:
        - Waits for any active acknowledgement to finish before playing.
        - Discards playback if this turn was cancelled.
        - Ensures audio plays cleanly without overlap.

        Returns True if played, False if cancelled or aborted.
        """
        if self._cancel_token.is_set():
            logger.info("Final response discarded: turn was cancelled.")
            return False

        # Wait for acknowledgement playback to finish
        if not self._ack_playback_done.wait(timeout=wait_for_ack_timeout):
            logger.warning("Timed out waiting for acknowledgement audio to finish.")

        if self._cancel_token.is_set():
            logger.info("Final response discarded after ack: turn was cancelled.")
            return False

        # Play final response
        self._play_wav_interruptible(wav_bytes)
        return not self._cancel_token.is_set()

    def cancel(self):
        """Immediately abort current turn playback and discard pending audio."""
        with self._lock:
            self._cancel_token.set()
            try:
                sd.stop()
            except Exception:
                pass
            self._ack_playback_done.set()

    def is_cancelled(self) -> bool:
        return self._cancel_token.is_set()

    def _play_wav_interruptible(self, wav_bytes: bytes):
        """Play WAV audio while listening for cancel signals."""
        if self._custom_player:
            self._custom_player(wav_bytes)
            return

        suppress_ctx = (
            self._echo_suppressor.suppress()
            if self._echo_suppressor and hasattr(self._echo_suppressor, "suppress")
            else None
        )

        try:
            if suppress_ctx:
                suppress_ctx.__enter__()

            buf = io.BytesIO(wav_bytes)
            data, sr = sf.read(buf, dtype="float32")
            sd.play(data, samplerate=sr)

            # Wait while polling cancellation token
            while sd.get_stream() and sd.get_stream().active:
                if self._cancel_token.is_set():
                    sd.stop()
                    break
                time.sleep(0.02)
        except Exception as exc:
            logger.error("Error during interruptible playback: %s", exc)
        finally:
            if suppress_ctx:
                try:
                    suppress_ctx.__exit__(None, None, None)
                except Exception:
                    pass


# Global default instance
hybrid_turn_manager = HybridTurnManager()
