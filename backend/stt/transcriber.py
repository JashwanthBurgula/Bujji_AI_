"""
stt/transcriber.py -- Production-grade speech-to-text transcriber using faster-whisper.

Implements the STTEngine protocol to decouple the STT engine from the rest of Bujji.
Provides:
  - Automatic device (CUDA/CPU) and compute_type selection.
  - Integration of audio preprocessing (high-pass filter, RMS gain, peak normalization).
  - Configurable decoding parameters (beam_size, multi-temperature fallback, VAD threshold).
  - Vocabulary priming via initial_prompt and hotwords.
  - Rapidfuzz fuzzy entity and command resolution for contact names and app targets.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

import numpy as np
import soundfile as sf

import env_setup
from stt.config import STTConfig, get_stt_config
from stt.filters import TranscriptionFilter, default_filter
from stt.preprocess import preprocess_audio
from stt.resolver import FuzzyCommandResolver, ResolutionResult, get_command_resolver

logger = logging.getLogger("bujji.stt.transcriber")


@dataclass
class TranscriptionResult:
    """
    Structured result of a speech-to-text transcription.
    Backwards-compatible with Bujji's existing TranscriptionResult.
    """
    text: str
    accepted: bool
    language: str = "en"
    confidence: float = 0.0
    no_speech_prob: float = 0.0
    duration_s: float = 0.0
    latency_s: float = 0.0
    passes: int = 1
    rejection_reason: str = ""
    segments: List[dict] = field(default_factory=list)
    vad: Optional[Any] = None

    # New fields for Phase 4 accuracy & fuzzy resolution
    raw_text: str = ""
    is_ambiguous: bool = False
    confirmation_question: Optional[str] = None
    resolution: Optional[ResolutionResult] = None
    stats: Dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        status = "OK" if self.accepted else f"REJECTED({self.rejection_reason})"
        amb = f", AMBIGUOUS({self.confirmation_question})" if self.is_ambiguous else ""
        return (
            f"TranscriptionResult({status}{amb}, lang={self.language}, "
            f"conf={self.confidence:.2f}, text={self.text!r})"
        )


@runtime_checkable
class STTEngine(Protocol):
    """Small interface for swapping STT engines without touching the rest of the pipeline."""

    def transcribe_numpy(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        utterance_tag: Optional[str] = None,
    ) -> TranscriptionResult:
        ...

    def transcribe_file(
        self,
        audio_path: str | Path,
    ) -> TranscriptionResult:
        ...


class WhisperTranscriber:
    """
    faster-whisper implementation of STTEngine.
    """

    def __init__(
        self,
        config: Optional[STTConfig] = None,
        resolver: Optional[FuzzyCommandResolver] = None,
        model_size: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        language: Optional[str] = None,
    ):
        base_cfg = config or get_stt_config()

        # Allow explicit parameter overrides for compatibility with WhisperSTT
        dev = device if device is not None else base_cfg.device
        comp = compute_type if compute_type is not None else base_cfg.compute_type
        m_size = model_size if model_size is not None else base_cfg.model_size
        lang = language if language is not None else base_cfg.stt_language

        self.config = STTConfig(
            sample_rate=base_cfg.sample_rate,
            highpass_cutoff_hz=base_cfg.highpass_cutoff_hz,
            highpass_order=base_cfg.highpass_order,
            target_peak=base_cfg.target_peak,
            target_rms_db=base_cfg.target_rms_db,
            max_gain_db=base_cfg.max_gain_db,
            min_energy_threshold=base_cfg.min_energy_threshold,
            denoise=base_cfg.denoise,
            denoise_stationary=base_cfg.denoise_stationary,
            debug_audio=base_cfg.debug_audio,
            debug_audio_dir=base_cfg.debug_audio_dir,
            pre_roll_ms=base_cfg.pre_roll_ms,
            post_roll_ms=base_cfg.post_roll_ms,
            model_size=m_size,
            device=dev,
            compute_type=comp,
            stt_language=lang,
            beam_size=base_cfg.beam_size,
            best_of=base_cfg.best_of,
            cpu_threads=base_cfg.cpu_threads,
            temperature=base_cfg.temperature,
            condition_on_previous_text=base_cfg.condition_on_previous_text,
            vad_filter=base_cfg.vad_filter,
            vad_threshold=base_cfg.vad_threshold,
            vad_min_silence_duration_ms=base_cfg.vad_min_silence_duration_ms,
            vad_speech_pad_ms=base_cfg.vad_speech_pad_ms,
            vad_min_speech_duration_ms=base_cfg.vad_min_speech_duration_ms,
            initial_prompt=base_cfg.initial_prompt,
            hotwords=base_cfg.hotwords,
            fuzzy_threshold=base_cfg.fuzzy_threshold,
            fuzzy_ambiguity_margin=base_cfg.fuzzy_ambiguity_margin,
            known_apps=list(base_cfg.known_apps),
            known_contacts=list(base_cfg.known_contacts),
        )

        self.resolver = resolver or get_command_resolver()
        self.filter = default_filter
        self._model = None
        self._resolved_device, self._resolved_compute = self.config.get_resolved_device_and_compute()
        self._init_model()

    def _init_model(self) -> None:
        """Load the faster-whisper model into memory."""
        import os as _os
        import shutil as _shutil
        from faster_whisper import WhisperModel

        # Windows without Developer Mode raises WinError 1314 on HuggingFace symlinks;
        # transparently fall back to copying blob files so model downloads never crash.
        try:
            import huggingface_hub.file_download as _hf_fd
            if not getattr(_hf_fd, "_bujji_safe_symlink", False):
                _orig_symlink = _hf_fd._create_symlink

                def _safe_symlink(src, dst, new_blob=False):
                    try:
                        return _orig_symlink(src, dst, new_blob=new_blob)
                    except OSError:
                        _os.makedirs(_os.path.dirname(dst), exist_ok=True)
                        src_abs = _os.path.normpath(_os.path.join(_os.path.dirname(dst), src)) if not _os.path.isabs(src) else src
                        _shutil.copy2(src_abs, dst)

                _hf_fd._create_symlink = _safe_symlink
                _hf_fd._bujji_safe_symlink = True
        except Exception:
            pass

        logger.info(
            "Loading faster-whisper model='%s' on device='%s' (compute_type='%s')...",
            self.config.model_size,
            self._resolved_device,
            self._resolved_compute,
        )
        t0 = time.time()
        model_kwargs = {
            "device": self._resolved_device,
            "compute_type": self._resolved_compute,
            "download_root": str(env_setup.WHISPER_CACHE),
        }
        if self._resolved_device == "cpu":
            threads_raw = _os.getenv("BUJJI_STT_CPU_THREADS")
            if threads_raw:
                cpu_threads = int(threads_raw)
            else:
                # Measured on i7-1355U (12T): 10 threads = 2009ms median vs 8=2553ms, 6=3098ms.
                # Reserve 2 threads for OS/GUI/audio so loopback is paused during decode anyway.
                n_cpus = _os.cpu_count() or 8
                cpu_threads = max(4, min(int(getattr(self.config, "cpu_threads", 10) or 10), max(4, n_cpus - 2)))
            if cpu_threads > 0:
                model_kwargs["cpu_threads"] = cpu_threads
        try:
            self._model = WhisperModel(
                self.config.model_size,
                **model_kwargs,
            )
        except Exception as exc:
            from voice.contracts import StreamingSTTError

            raise StreamingSTTError(
                f"Failed to load faster-whisper model '{self.config.model_size}': {exc}. "
                "Check BUJJI_WHISPER_MODEL or download the model before starting (no silent downgrade).",
                details={
                    "model_size": self.config.model_size,
                    "device": self._resolved_device,
                    "compute_type": self._resolved_compute,
                },
            ) from exc
        elapsed = time.time() - t0
        logger.info("faster-whisper '%s' loaded in %.2fs.", self.config.model_size, elapsed)

    def warmup(self) -> float:
        """Run a 1-second silent warmup pass so the first live turn avoids cold JIT latency."""
        t0 = time.perf_counter()
        silent = np.zeros(self.config.sample_rate, dtype=np.float32)
        try:
            list(self._model.transcribe(silent, beam_size=1, vad_filter=False)[0])
        except Exception as exc:
            logger.debug("STT warmup skipped: %s", exc)
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def preload_async(self):
        """Warm the already-loaded model in a background daemon thread."""
        import threading

        t = threading.Thread(target=self.warmup, name="bujji-stt-warmup", daemon=True)
        t.start()
        return t

    def transcribe_numpy(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        utterance_tag: Optional[str] = None,
    ) -> TranscriptionResult:
        """
        Transcribe raw audio from a numpy array with full preprocessing and decoding optimizations.
        """
        t0 = time.time()
        if len(audio) == 0:
            return TranscriptionResult(
                text="", accepted=False, rejection_reason="empty_audio", duration_s=0.0
            )

        # 1. Audio Preprocessing (High-pass 80 Hz + RMS gain boost / Peak 0.90)
        t_prep0 = time.perf_counter()
        processed_audio, stats = preprocess_audio(
            audio,
            sample_rate=sample_rate,
            config=self.config,
            utterance_tag=utterance_tag,
        )
        stt_preprocess_ms = round((time.perf_counter() - t_prep0) * 1000.0, 2)
        stats["stt_preprocess_ms"] = stt_preprocess_ms
        duration_s = stats["duration_s"]
        t_decode0 = time.perf_counter()

        if duration_s < 0.15:
            return TranscriptionResult(
                text="",
                accepted=False,
                rejection_reason="too_short_after_preprocessing",
                duration_s=duration_s,
                stats=stats,
            )

        # 2. Configure language (pin to English or Telugu if configured, or bilingual detect)
        import os as _os
        import math as _math
        lang = None
        auto_te_prob = 0.0
        en_prompt = getattr(self.config, "english_initial_prompt", None) or (
            "Hello Bujji, how are you today? Open YouTube, Spotify, WhatsApp, Chrome, Notepad."
        )
        beam_env = _os.getenv("BUJJI_STT_BEAM_SIZE")
        effective_beam = int(beam_env) if beam_env else self.config.beam_size
        best_env = _os.getenv("BUJJI_STT_BEST_OF")
        effective_best_of = int(best_env) if best_env else self.config.best_of
        vad_env = _os.getenv("BUJJI_STT_VAD_FILTER")
        effective_vad = (
            vad_env.strip().lower() in ("1", "true", "yes", "on")
            if vad_env is not None and vad_env.strip() != ""
            else self.config.vad_filter
        )

        # Fast path for bilingual auto-detect: encode audio ONCE, reuse encoder_output
        # for language detection + primary decoding (+ zero-reencode EN retry if needed).
        single_pass_used = False
        segments = []
        info = None

        if (
            (not self.config.stt_language or self.config.stt_language == "auto")
            and len(processed_audio) <= int(16000 * 29.5)
            and hasattr(self._model, "feature_extractor")
            and hasattr(self._model, "encode")
            and hasattr(self._model, "generate_with_fallback")
            and hasattr(self._model, "hf_tokenizer")
            and hasattr(self._model, "get_prompt")
            and hasattr(getattr(self._model, "model", None), "detect_language")
        ):
            try:
                from types import SimpleNamespace
                from faster_whisper.audio import pad_or_trim
                from faster_whisper.tokenizer import Tokenizer
                from faster_whisper.transcribe import TranscriptionOptions

                speech_audio = processed_audio
                if effective_vad:
                    try:
                        from faster_whisper.vad import VadOptions, get_speech_timestamps, collect_chunks
                        vad_opts = VadOptions(
                            threshold=self.config.vad_threshold,
                            min_silence_duration_ms=self.config.vad_min_silence_duration_ms,
                            speech_pad_ms=self.config.vad_speech_pad_ms,
                            min_speech_duration_ms=self.config.vad_min_speech_duration_ms,
                        )
                        chunks_ts = get_speech_timestamps(processed_audio, vad_opts)
                        if chunks_ts:
                            chunks_audio, _ = collect_chunks(processed_audio, chunks_ts)
                            if chunks_audio:
                                speech_audio = np.concatenate(chunks_audio, axis=0)
                    except Exception:
                        speech_audio = processed_audio

                features = self._model.feature_extractor(speech_audio)
                seg_features = pad_or_trim(features[..., : self._model.feature_extractor.nb_max_frames])
                encoder_output = self._model.encode(seg_features)

                raw_probs = self._model.model.detect_language(encoder_output)[0]
                probs_dict = {tok[2:-2]: prob for tok, prob in raw_probs}
                p_te = float(probs_dict.get("te", 0.0))
                p_en = float(probs_dict.get("en", 0.0))
                auto_te_prob = p_te
                if p_te >= 0.45 and p_te >= p_en * 1.35:
                    lang = "te"
                    lang_prob = p_te
                else:
                    lang = "en"
                    lang_prob = p_en
                logger.info(
                    "Bilingual STT auto-detect (1-pass): p(te)=%.3f, p(en)=%.3f -> selected='%s'",
                    p_te, p_en, lang,
                )

                def _decode_from_enc(target_lang: str, prompt_text: Optional[str]):
                    tok = Tokenizer(
                        self._model.hf_tokenizer,
                        self._model.model.is_multilingual,
                        task="transcribe",
                        language=target_lang,
                    )
                    prev_tokens: List[int] = []
                    if prompt_text and prompt_text.strip():
                        prev_tokens = tok.encode(" " + prompt_text.strip())
                    prompt_ids = self._model.get_prompt(
                        tok,
                        previous_tokens=prev_tokens,
                        without_timestamps=True,
                        hotwords=self.config.hotwords,
                    )
                    opts = TranscriptionOptions(
                        beam_size=effective_beam,
                        best_of=effective_best_of,
                        patience=1.0,
                        length_penalty=1.0,
                        repetition_penalty=1.2,
                        no_repeat_ngram_size=3,
                        log_prob_threshold=-1.0,
                        no_speech_threshold=0.6,
                        compression_ratio_threshold=2.4,
                        condition_on_previous_text=self.config.condition_on_previous_text,
                        prompt_reset_on_temperature=0.5,
                        temperatures=tuple(self.config.temperature) or (0.0,),
                        initial_prompt=prompt_text,
                        prefix=None,
                        suppress_blank=True,
                        suppress_tokens=[-1],
                        without_timestamps=True,
                        max_initial_timestamp=1.0,
                        word_timestamps=False,
                        prepend_punctuations="\"'([{-",
                        append_punctuations="\"'.!?:)]}",
                        multilingual=False,
                        max_new_tokens=160,
                        clip_timestamps="0",
                        hallucination_silence_threshold=1.5,
                        hotwords=self.config.hotwords,
                    )
                    gen_res, avg_lp, _temp, _cr = self._model.generate_with_fallback(
                        encoder_output, prompt_ids, tok, opts
                    )
                    tokens = [t for t in gen_res.sequences_ids[0] if t < tok.eot]
                    decoded_text = tok.decode(tokens).strip()
                    ns_prob = float(getattr(gen_res, "no_speech_prob", 0.0) or 0.0)
                    seg_obj = SimpleNamespace(
                        text=decoded_text,
                        avg_logprob=float(avg_lp),
                        no_speech_prob=ns_prob,
                    )
                    return ([seg_obj] if decoded_text else []), float(avg_lp), decoded_text

                active_prompt = en_prompt if lang == "en" else self.config.initial_prompt
                segments, avg_lp, decoded_text = _decode_from_enc(lang, active_prompt)
                info = SimpleNamespace(language=lang, language_probability=lang_prob)

                # Fast zero-reencode English safety net if Telugu decode has low confidence or Devanagari leak
                has_devanagari = any("\u0900" <= ch <= "\u097F" for ch in decoded_text)
                te_conf = _math.exp(max(-5.0, min(0.0, avg_lp))) if segments else 0.0
                if lang == "te" and (has_devanagari or (auto_te_prob < 0.80 and te_conf < 0.42) or not segments):
                    en_segs, en_avg_lp, _ = _decode_from_enc("en", en_prompt)
                    if en_segs and (has_devanagari or not segments or en_avg_lp > avg_lp):
                        segments = en_segs
                        lang = "en"
                        info = SimpleNamespace(language="en", language_probability=p_en)
                        logger.info(
                            "Auto-detect 1-pass Telugu retry->English won: te_lp=%.2f -> en_lp=%.2f (devanagari=%s)",
                            avg_lp, en_avg_lp, has_devanagari,
                        )
                single_pass_used = True
            except Exception as sp_exc:
                logger.debug("Single-pass STT fallback to standard 2-pass: %s", sp_exc)
                single_pass_used = False

        if not single_pass_used:
            if self.config.stt_language and self.config.stt_language != "auto":
                lang = self.config.stt_language
            else:
                try:
                    _, _, all_probs = self._model.detect_language(processed_audio)
                    probs_dict = dict(all_probs)
                    p_te = probs_dict.get("te", 0.0)
                    p_en = probs_dict.get("en", 0.0)
                    auto_te_prob = p_te
                    if p_te >= 0.45 and p_te >= p_en * 1.35:
                        lang = "te"
                    else:
                        lang = "en"
                    logger.info(
                        "Bilingual STT auto-detect: p(te)=%.3f, p(en)=%.3f -> selected='%s'",
                        p_te, p_en, lang,
                    )
                except Exception as e:
                    logger.warning("Bilingual language detection failed: %s; defaulting to 'en'", e)
                    lang = "en"

            active_prompt = en_prompt if lang == "en" else self.config.initial_prompt

            # 3. faster-whisper decoding with tuned VAD & vocabulary priming
            try:
                segments_gen, info = self._model.transcribe(
                    processed_audio,
                    language=lang,
                    beam_size=effective_beam,
                    best_of=effective_best_of,
                    temperature=list(self.config.temperature),
                    condition_on_previous_text=self.config.condition_on_previous_text,
                    repetition_penalty=1.2,
                    no_repeat_ngram_size=3,
                    hallucination_silence_threshold=1.5,
                    compression_ratio_threshold=2.4,
                    vad_filter=effective_vad,
                    vad_parameters={
                        "threshold": self.config.vad_threshold,
                        "min_silence_duration_ms": self.config.vad_min_silence_duration_ms,
                        "speech_pad_ms": self.config.vad_speech_pad_ms,
                        "min_speech_duration_ms": self.config.vad_min_speech_duration_ms,
                    },
                    initial_prompt=active_prompt,
                    hotwords=self.config.hotwords,
                )
                segments = list(segments_gen)
                if (
                    self.config.stt_language == "auto"
                    and lang == "te"
                    and auto_te_prob < 0.70
                ):
                    if segments:
                        avg_lp = sum(getattr(s, "avg_logprob", -1.5) for s in segments) / len(segments)
                        te_conf = _math.exp(max(-5.0, min(0.0, avg_lp)))
                    else:
                        avg_lp = -5.0
                        te_conf = 0.0
                    if te_conf < 0.42:
                        en_segs_gen, en_info = self._model.transcribe(
                            processed_audio,
                            language="en",
                            beam_size=effective_beam,
                            best_of=effective_best_of,
                            temperature=list(self.config.temperature),
                            condition_on_previous_text=self.config.condition_on_previous_text,
                            repetition_penalty=1.2,
                            no_repeat_ngram_size=3,
                            hallucination_silence_threshold=1.5,
                            compression_ratio_threshold=2.4,
                            vad_filter=effective_vad,
                            initial_prompt=en_prompt,
                            hotwords=self.config.hotwords,
                        )
                        en_segments = list(en_segs_gen)
                        en_avg_lp = (
                            sum(getattr(s, "avg_logprob", -1.5) for s in en_segments) / len(en_segments)
                            if en_segments else -5.0
                        )
                        if en_segments and en_avg_lp > avg_lp:
                            segments = en_segments
                            info = en_info
                            lang = "en"
                            logger.info(
                                "Auto-detect Telugu retry->English won: te_lp=%.2f (conf=%.2f) < en_lp=%.2f",
                                avg_lp, te_conf, en_avg_lp,
                            )
            except Exception as e:
                logger.error("Whisper transcription failed: %s", e)
                return TranscriptionResult(
                    text="",
                    accepted=False,
                    rejection_reason=f"whisper_error: {e}",
                    duration_s=duration_s,
                    latency_s=time.time() - t0,
                    stats=stats,
                )

        stt_decode_ms = round((time.perf_counter() - t_decode0) * 1000.0, 2)
        stats["stt_decode_ms"] = stt_decode_ms
        latency = time.time() - t0

        if not segments:
            return TranscriptionResult(
                text="",
                accepted=False,
                language=info.language or "en",
                rejection_reason="no_speech_segments",
                duration_s=duration_s,
                latency_s=latency,
                stats=stats,
            )

        # Extract text and compute segment metrics
        raw_text = " ".join([s.text.strip() for s in segments if s.text.strip()]).strip()

        # Compute average logprob and no_speech_prob
        avg_logprob = float(np.mean([s.avg_logprob for s in segments])) if segments else -2.0
        no_speech_prob = float(np.max([s.no_speech_prob for s in segments])) if segments else 1.0

        # Normalise confidence: logprob -1.0 -> ~0.37, 0.0 -> 1.0
        confidence = float(np.clip(np.exp(avg_logprob), 0.0, 1.0))

        if not raw_text or no_speech_prob > 0.85:
            return TranscriptionResult(
                text="",
                accepted=False,
                raw_text=raw_text,
                language=info.language or "en",
                confidence=confidence,
                no_speech_prob=no_speech_prob,
                duration_s=duration_s,
                latency_s=latency,
                rejection_reason="no_speech_high_prob",
                stats=stats,
            )

        # Apply TranscriptionFilter (checks repetition, hallucinations, expected language)
        filter_res = self.filter.filter(
            raw_text=raw_text,
            language=info.language or "en",
            avg_logprob=avg_logprob,
            no_speech_prob=no_speech_prob,
            audio_duration_s=duration_s,
        )
        if not filter_res.accepted:
            logger.info(
                "STT transcription filtered out: raw=%r reason=%s",
                raw_text,
                filter_res.rejection_reason,
            )
            return TranscriptionResult(
                text="",
                raw_text=raw_text,
                accepted=False,
                language=info.language or "en",
                confidence=confidence,
                no_speech_prob=no_speech_prob,
                duration_s=duration_s,
                latency_s=latency,
                rejection_reason=f"filter_{filter_res.rejection_reason}",
                stats=stats,
            )
        raw_text = filter_res.text

        # Normalize domain terms & Indian-English ASR slips before fuzzy command matching
        try:
            from brain.wake_normalizer import canonicalize_asr_text
            raw_text = canonicalize_asr_text(raw_text)
        except Exception:
            pass

        # 4. Fuzzy Command Resolution (rapidfuzz)
        resolution = self.resolver.resolve(raw_text)
        final_text = resolution.resolved_text

        is_ambiguous = resolution.is_ambiguous
        confirmation_q = resolution.confirmation_question

        logger.info(
            "[STT OK] raw=%r -> resolved=%r | lang=%s | conf=%.2f | latency=%.2fs (prep=%.1fms decode=%.1fms)",
            raw_text,
            final_text,
            info.language,
            confidence,
            latency,
            stt_preprocess_ms,
            stt_decode_ms,
        )

        # Content-aware language refinement:
        # If decoded text contains Telugu Unicode script, it is definitively Telugu.
        # If decoded text is pure Latin/ASCII, it is English.
        detected_lang = info.language or lang or "en"
        if any("\u0C00" <= ch <= "\u0C7F" for ch in final_text):
            detected_lang = "te"
        elif all(ord(c) < 128 for c in final_text):
            detected_lang = "en"

        return TranscriptionResult(
            text=final_text,
            raw_text=raw_text,
            accepted=True,
            language=detected_lang,
            confidence=confidence,
            no_speech_prob=no_speech_prob,
            duration_s=duration_s,
            latency_s=latency,
            passes=1,
            rejection_reason="",
            segments=[s._asdict() if hasattr(s, "_asdict") else s.__dict__ for s in segments],
            is_ambiguous=is_ambiguous,
            confirmation_question=confirmation_q,
            resolution=resolution,
            stats=stats,
        )

    def transcribe_file(
        self,
        audio_path: str | Path,
    ) -> TranscriptionResult:
        """Transcribe an audio file from disk."""
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=False)
        return self.transcribe_numpy(data, sample_rate=sr)
