"""
stt/__init__.py -- Speech-to-text package for Bujji AI.

Exports:
  STTConfig             -- centralized tunable configuration
  get_stt_config        -- global config accessor
  preprocess_audio      -- deterministic preprocessing pipeline (80Hz HPF + RMS/peak gain)
  AudioPreprocessor     -- OO preprocessor interface
  FuzzyCommandResolver  -- rapidfuzz fuzzy entity and command resolver
  ResolutionResult      -- structured fuzzy resolution output
  get_command_resolver  -- global resolver accessor
  STTEngine             -- protocol for swappable STT engines
  WhisperTranscriber    -- production faster-whisper transcriber
  WhisperSTT            -- backwards-compatible Whisper engine
  TranscriptionResult   -- structured transcription result
  PushToTalkRecorder    -- push-to-talk recorder with pre-roll/post-roll buffers
  SilenceBasedRecorder  -- VAD-based auto-stop recorder
  WakeWordDetector      -- wake word trigger detector
  TriggerMode           -- trigger mode enum
  EnergyVAD             -- energy-based VAD
  play_activation_chime -- audio chimes
  play_done_chime
  play_error_chime
"""

from stt.config import STTConfig, get_stt_config
from stt.preprocess import AudioPreprocessor, preprocess_audio
from stt.resolver import FuzzyCommandResolver, ResolutionResult, get_command_resolver
from stt.transcriber import STTEngine, TranscriptionResult, WhisperTranscriber
from stt.whisper_stt import WhisperSTT, ALLOWED_LANGUAGES, LANGUAGE_FALLBACK
from stt.recorder import PushToTalkRecorder, list_input_devices
from stt.silence_detector import SilenceBasedRecorder
from stt.wake_word import WakeWordDetector, TriggerMode
from stt.chime import play_activation_chime, play_done_chime, play_error_chime
from stt.vad import EnergyVAD, VADResult, default_vad
from stt.filters import TranscriptionFilter, FilterResult, default_filter
from stt.echo_suppressor import EchoSuppressor, echo_suppressor

__all__ = [
    "STTConfig",
    "get_stt_config",
    "preprocess_audio",
    "AudioPreprocessor",
    "FuzzyCommandResolver",
    "ResolutionResult",
    "get_command_resolver",
    "STTEngine",
    "WhisperTranscriber",
    "WhisperSTT",
    "TranscriptionResult",
    "PushToTalkRecorder",
    "SilenceBasedRecorder",
    "WakeWordDetector",
    "TriggerMode",
    "play_activation_chime",
    "play_done_chime",
    "play_error_chime",
    "list_input_devices",
    "EnergyVAD",
    "VADResult",
    "default_vad",
    "TranscriptionFilter",
    "FilterResult",
    "default_filter",
    "ALLOWED_LANGUAGES",
    "LANGUAGE_FALLBACK",
    "EchoSuppressor",
    "echo_suppressor",
]
