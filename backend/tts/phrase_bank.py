"""
tts/phrase_bank.py — Local-first pre-rendered Mother Voice phrase bank.

Provides sub-millisecond retrieval of cached, verified Mother Voice audio
phrases for hybrid turn-taking, acknowledgements, repeat requests, and
confirmations. Zero network, zero TTS API calls, zero dynamic inference latency.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class PhraseBank:
    """Manages pre-rendered Mother Voice audio phrases stored locally."""

    DEFAULT_PHRASE_DIR = (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Bujji"
        / "voice_profiles"
        / "mother"
        / "phrase_bank"
    )

    DEFAULT_APPROVED_SAMPLES_DIR = Path(r"C:\Users\Jashwanth\OneDrive\Desktop\Bujji_samples")

    def __init__(
        self,
        phrase_dir: Optional[Path] = None,
        manifest_file: Optional[Path] = None,
        approved_samples_dir: Optional[Path] = None,
        verify_hashes: bool = True,
    ):
        self._dir = Path(phrase_dir or self.DEFAULT_PHRASE_DIR)
        self._manifest_file = Path(
            manifest_file or (self._dir / "phrase_manifest.json")
        )
        self._approved_dir = (
            Path(approved_samples_dir)
            if approved_samples_dir is not None
            else (
                Path(os.environ.get("BUJJI_APPROVED_SAMPLES_DIR", self.DEFAULT_APPROVED_SAMPLES_DIR))
                if manifest_file is None
                else None
            )
        )
        self._verify_hashes = verify_hashes
        self._phrases: Dict[str, dict] = {}
        self._audio_cache: Dict[str, bytes] = {}
        self._loaded = False
        self._load()

    @property
    def is_available(self) -> bool:
        return self._loaded and len(self._audio_cache) > 0

    @property
    def phrase_ids(self) -> List[str]:
        return list(self._phrases.keys())

    def _load(self):
        if self._manifest_file.is_file():
            try:
                raw = self._manifest_file.read_text(encoding="utf-8")
                data = json.loads(raw)
                entries = data.get("phrases", [])
                for entry in entries:
                    pid = entry.get("phrase_id")
                    fname = entry.get("filename")
                    expected_hash = entry.get("sha256", "").lower()
                    if not pid or not fname:
                        continue

                    wav_path = self._dir / fname
                    if not wav_path.is_file():
                        # Try fallback relative to manifest
                        wav_path = self._manifest_file.parent / fname

                    if not wav_path.is_file():
                        logger.debug("Phrase file %s not found on disk.", fname)
                        continue

                    try:
                        wav_bytes = wav_path.read_bytes()
                        if self._verify_hashes and expected_hash:
                            actual_hash = hashlib.sha256(wav_bytes).hexdigest().lower()
                            if actual_hash != expected_hash:
                                logger.warning(
                                    "SHA-256 mismatch for phrase %s (%s). Skipping.",
                                    pid,
                                    fname,
                                )
                                continue

                        self._phrases[pid] = entry
                        self._audio_cache[pid] = wav_bytes
                    except Exception as exc:
                        logger.warning("Error loading phrase audio %s: %s", fname, exc)
            except Exception as exc:
                logger.warning(
                    "Failed to parse phrase bank manifest %s: %s",
                    self._manifest_file,
                    exc,
                )
        else:
            logger.debug(
                "Phrase bank manifest not found at %s. Checking fallback approved samples.",
                self._manifest_file,
            )

        # Also load verified approved benchmark samples if available
        if self._approved_dir and self._approved_dir.is_dir():
            approved_manifest = self._approved_dir / "sample_manifest.json"
            if approved_manifest.is_file():
                try:
                    raw_approved = approved_manifest.read_text(encoding="utf-8")
                    approved_data = json.loads(raw_approved)
                    sample_entries = approved_data.get("Samples", [])
                    for entry in sample_entries:
                        fname = entry.get("Filename")
                        expected_hash = entry.get("SHA256", "").lower()
                        text = entry.get("SynthesizedText", "")
                        lang_label = entry.get("Language", "").lower()
                        if not fname:
                            continue
                        wav_path = self._approved_dir / fname
                        if not wav_path.is_file():
                            continue
                        try:
                            wav_bytes = wav_path.read_bytes()
                            if self._verify_hashes and expected_hash:
                                actual_hash = hashlib.sha256(wav_bytes).hexdigest().lower()
                                if actual_hash != expected_hash:
                                    continue

                            if "vc1_english_steps4" in fname:
                                pid = "en_greeting_howareyou"
                            elif "vc1_ab_telugu_ref" in fname:
                                pid = "te_greeting_howareyou"
                            elif "vc1_runtime_te_20261022_180947" in fname:
                                pid = "te_greeting_today"
                            elif "vc1_tenglish_steps4" in fname:
                                # Phonetically corrupted benchmark clip; skip loading into live phrase bank
                                continue
                            else:
                                pid = f"approved_{Path(fname).stem}"

                            self._phrases[pid] = {
                                "phrase_id": pid,
                                "filename": fname,
                                "text": text,
                                "language": lang_label,
                                "category": "approved_benchmark",
                                "path": str(wav_path),
                            }
                            self._audio_cache[pid] = wav_bytes
                        except Exception as exc:
                            logger.debug("Error loading approved sample %s: %s", fname, exc)
                except Exception as exc:
                    logger.debug("Could not load approved samples manifest: %s", exc)

        if self._audio_cache:
            self._loaded = True
            logger.info(
                "PhraseBank loaded %d verified phrases from %s",
                len(self._audio_cache),
                self._dir,
            )

    def get_phrase_bytes(self, phrase_id: str) -> Optional[bytes]:
        """Return the raw WAV bytes for a given phrase ID."""
        return self._audio_cache.get(phrase_id)

    def get_phrase_info(self, phrase_id: str) -> Optional[dict]:
        """Return metadata for a given phrase ID."""
        return self._phrases.get(phrase_id)

    def get_contextual_response(
        self,
        text: str,
        language: str = "en",
    ) -> Optional[tuple[str, bytes]]:
        """Match common user intents (e.g. greetings, 'how are you today') to pre-rendered maternal responses.

        Returns (response_text, wav_bytes) or None if no pre-rendered match.
        """
        import re
        norm = (text or "").strip().lower()
        lang = (language or "en").strip().lower()

        # Strict check: Never replace actionable queries, tools, messaging, or tasks with canned greetings.
        has_action_intent = any(
            re.search(pat, norm)
            for pat in [
                r"\btime\b",
                r"\bdate\b",
                r"\bclock\b",
                r"\bweather\b",
                r"\btemperature\b",
                r"\balarm\b",
                r"\btimer\b",
                r"\bremind\b",
                r"\bopen\b",
                r"\blaunch\b",
                r"\bclose\b",
                r"\bsearch\b",
                r"\bgoogle\b",
                r"\bcalculate\b",
                r"\bplay\b",
                r"\bvolume\b",
                r"\bbattery\b",
                r"\bsystem\b",
                r"\bsend\b",
                r"\bmessage\b",
                r"\bwhatsapp\b",
                r"\bcall\b",
                r"\bphone\b",
                r"\bdial\b",
                r"\btext\b",
                r"\bwrite\b",
                r"\btype\b",
                r"\bemail\b",
                r"\bmail\b",
                r"\bchat\b",
                r"\bscreenshot\b",
                r"\block\b",
                r"\bwhat\s+(?:is|was|will|are)\b",
                r"\bwho\s+(?:is|was)\b",
                r"\bwhere\s+(?:is|are)\b",
                r"\bwhen\s+(?:is|was|will)\b",
                r"\bwhy\b",
                r"సమయం",
                r"తేదీ",
                r"వాతావరణం",
                r"సందేశం",
                r"మెసేజ్",
                r"ఫోన్",
                r"కాల్",
            ]
        ) or (len(norm.split()) > 6)
        if has_action_intent:
            return None

        is_greeting = any(
            re.search(pat, norm)
            for pat in [
                r"^(?:bujji|hey\s+bujji|hello\s+bujji)\s*$",
                r"\b(?:hello|hi|hey)\b",
                r"\bhow\s+are\s+you\b",
                r"\bhow('?s| is)\s+it\s+going\b",
                r"\bhow\s+do\s+you\s+do\b",
                r"\bgood\s+(?:morning|afternoon|evening)\b",
                r"\bnamaskaram\b",
                r"\bnamaste\b",
                r"\bnamasthe\b",
                r"\bela\s+unnaru\b",
                r"\bela\s+unnavu?\b",
                r"\bela\s+vunnavu?\b",
                r"\bela\s+vunnaru\b",
                r"\bbaagunnara\b",
                r"\bbagunnara\b",
                r"\bbagunava\b",
                r"\bbagunnava\b",
                r"\bare\s+you\s+there\b",
                r"\byou\s+there\b",
                r"\bunnava\b",
                r"\bunnara\b",
                r"\bikkada\s+unnava\b",
                r"\bakkada\s+unnara\b",
                r"నమస్కారం",
                r"నమస్తే",
                r"ఎలా\s+ఉన్నారు",
                r"ఎలా\s+ఉన్నావు",
                r"బాగున్నారా",
                r"బాగున్నానా",
                r"ఉన్నారు",
                r"ఉన్నావా",
                r"ఉన్నారా",
                r"మీరున్నాడి",
                r"మీరున్నారా",
            ]
        )

        if is_greeting:
            if lang.startswith("te") or any(k in norm for k in ("namaskaram", "namaste", "namasthe", "ela", "baagun", "bagun", "నమస్కారం", "ఎలా", "ఉన్న", "unn")):
                pid = "te_greeting_today" if "te_greeting_today" in self._audio_cache else "te_greeting_howareyou"
                if pid in self._audio_cache:
                    phrase_entry = self._phrases.get(pid, {})
                    reply_text = phrase_entry.get("text", "నమస్కారం, ఈ రోజు మీరు ఎలా ఉన్నారు?")
                    return reply_text, self._audio_cache[pid]
            elif any(x in lang for x in ("mixed", "te-en", "en-te")):
                pid = "te_greeting_today" if "te_greeting_today" in self._audio_cache else "en_greeting_howareyou"
                if pid in self._audio_cache:
                    phrase_entry = self._phrases.get(pid, {})
                    reply_text = phrase_entry.get("text", "Hello, how are you today? I hope you are doing well.")
                    return reply_text, self._audio_cache[pid]
            else:
                pid = "en_greeting_howareyou"
                if pid in self._audio_cache:
                    phrase_entry = self._phrases.get(pid, {})
                    reply_text = phrase_entry.get("text", "Hello, how are you today? I hope you are doing well.")
                    return reply_text, self._audio_cache[pid]

        is_office_status = any(
            re.search(pat, norm)
            for pat in [
                r"\boffice\b",
                r"\bmeeting\b",
                r"\bvelthunna\b",
                r"\bvelthunnanu\b",
                r"\bvelthunnaanu\b",
                r"ఆఫీస్",
                r"వెళ్తున్నాను",
                r"మీటింగ్",
            ]
        )
        if is_office_status and "mixed_status_office" in self._audio_cache:
            phrase_entry = self._phrases.get("mixed_status_office", {})
            reply_text = phrase_entry.get("text", "నేను office కి వెళ్తున్నాను, evening meeting ఉంది.")
            return reply_text, self._audio_cache["mixed_status_office"]

        return None

    def _is_phrase_safe(self, phrase_id: str) -> bool:
        """Guard against serving English/mixed clips generated by the Telugu-only t3_mtl_te model."""
        if phrase_id not in self._audio_cache:
            return False
        info = self._phrases.get(phrase_id, {})
        model = str(info.get("generation_settings", {}).get("model", "")).lower()
        lang = str(info.get("language", "")).lower()
        if "t3_mtl_te" in model and (lang == "en" or phrase_id.startswith(("en_", "mixed_"))):
            logger.warning(
                "Skipping unsafe phrase '%s' generated with '%s' for lang='%s'.",
                phrase_id,
                model,
                lang,
            )
            return False
        return True

    def get_acknowledgement(
        self,
        language: str,
        is_working: bool = True,
    ) -> Optional[bytes]:
        """Select an appropriate acknowledgement phrase for the given language.

        Parameters
        ----------
        language: 'te', 'en', 'mixed', 'te-en', etc.
        is_working: True for 'One moment / checking', False for brief 'Sure / okay'.
        """
        raw = (language or "en").strip().lower()
        if raw in ("mixed", "te-en", "en-te", "te_en", "telugu-english", "tenglish"):
            pid = "mixed_ack_checking" if is_working else "mixed_ack_sure"
        elif raw.startswith("te"):
            pid = "te_ack_checking" if is_working else "te_ack_sure"
        else:
            pid = "en_ack_checking" if is_working else "en_ack_sure"

        # Fallback to English if the specific phrase is missing
        if pid not in self._audio_cache:
            pid = "en_ack_checking" if is_working else "en_ack_sure"

        if not self._is_phrase_safe(pid):
            return None
        return self._audio_cache.get(pid)

    def get_repeat_prompt(self, language: str) -> Optional[bytes]:
        """Select a phrase requesting the user to repeat."""
        raw = (language or "en").strip().lower()
        if raw in ("mixed", "te-en", "en-te", "te_en", "telugu-english", "tenglish"):
            pid = "mixed_repeat"
        elif raw.startswith("te"):
            pid = "te_repeat"
        else:
            pid = "en_repeat"

        if pid not in self._audio_cache:
            pid = "en_repeat"
        if not self._is_phrase_safe(pid):
            return None
        return self._audio_cache.get(pid)

    def get_confirmation(self, language: str, text: Optional[str] = None) -> Optional[bytes]:
        """Select a safe confirmation / completion phrase matching the requested text and language."""
        raw = (language or "en").strip().lower()
        norm_text = (text or "").strip().lower().rstrip("!.,")
        prefer_confirmed = norm_text in ("done", "task complete", "completed")

        if raw in ("mixed", "te-en", "en-te", "te_en", "telugu-english", "tenglish"):
            candidates = (
                ["mixed_confirmed", "mixed_ack_sure", "te_confirmed", "en_confirmed"]
                if prefer_confirmed
                else ["mixed_ack_sure", "mixed_confirmed"]
            )
        elif raw.startswith("te"):
            candidates = (
                ["te_confirmed", "te_ack_sure"]
                if prefer_confirmed
                else ["te_ack_sure", "te_confirmed"]
            )
        else:
            candidates = (
                ["en_confirmed", "en_ack_sure"]
                if prefer_confirmed
                else ["en_ack_sure", "en_confirmed"]
            )

        for pid in candidates:
            if self._is_phrase_safe(pid):
                return self._audio_cache.get(pid)
        return None


# Global default instance
phrase_bank = PhraseBank()
