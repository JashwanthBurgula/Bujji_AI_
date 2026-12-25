"""
backend/tests/test_phase1_6_ears.py -- Phase P1.6 (Ears) deterministic headless test suite.

Covers:
  - evals/voice/manifest.jsonl exact counts (40 EN, 30 TE, 30 code-switch = 100) and key terms
  - Resumable recorder progress tracking (split sessions)
  - Benchmark WER math, strict exact intent+target command matching (NO fuzzy pass), Markdown table
  - Editable config/stt_vocab.json + vocab.py prompt/hotwords builder (with BUJJI_STT_VOCAB_PATH)
  - 3-tier ConfidenceGate (ACT / ECHO_CONFIRM / ANSWER / ASK_REPEAT) + task_id structured logging
  - SileroVADAdapter graceful EnergyVAD fallback + semantic connector pause extension
  - Explicit StreamingSTTError on empty/missing Whisper model (no silent downgrade)
  - voice_loop._run_turn pushes transcript to Orb pill and enforces 3-tier confidence gate
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
EVAL_DIR = REPO_ROOT / "evals" / "voice"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from benchmark_stt import (  # noqa: E402
    ModelBenchmarkResult,
    compute_wer,
    extract_intent_and_target,
    is_exact_command_match,
    render_markdown_table,
)
from record_set import count_recorded, load_manifest  # noqa: E402
from stt.confidence import ConfidenceTier, evaluate_confidence  # noqa: E402
from stt.silero_vad import SileroVADAdapter  # noqa: E402
from stt.vocab import build_vocab_prompts, load_vocab_file  # noqa: E402
from voice.contracts import StreamingSTTError  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Personal Voice Eval Manifest & Resumable Recorder
# ---------------------------------------------------------------------------

def test_voice_eval_manifest_counts_and_required_prompts():
    manifest_path = EVAL_DIR / "manifest.jsonl"
    items = load_manifest(manifest_path)
    assert len(items) == 100

    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids)), "Manifest IDs must be unique"

    langs = [it["lang"] for it in items]
    assert langs.count("en") == 40
    assert langs.count("te") == 30
    assert langs.count("code-switch") == 30

    joined = " | ".join(it["prompt_text"].lower() for it in items)
    for required in (
        "ippudu time entha",
        "youtube open cheyyi",
        "joke",
        "hyderabad",
        "aapu",
        "bye",
        "bytesentinel",
        "aivideozz",
    ):
        assert required in joined, f"Missing required prompt term: {required}"


def test_resumable_recorder_counts_existing_wavs(tmp_path: Path):
    items = load_manifest(EVAL_DIR / "manifest.jsonl")
    for it in items[:37]:
        (tmp_path / f"{it['id']}.wav").write_bytes(b"RIFF")
    assert count_recorded(items, tmp_path) == 37


# ---------------------------------------------------------------------------
# 2. Benchmark WER, Strict Exact Match (NO fuzzy), and Table Formatting
# ---------------------------------------------------------------------------

def test_benchmark_wer_and_strict_exact_command_match():
    edits, ref_len = compute_wer("open youtube now", "open youtube")
    assert edits == 1 and ref_len == 3
    assert compute_wer("Ippudu time entha?", "ippudu time entha") == (0, 3)

    # Exact match passes
    item_te = {"expected_intent": "time", "expected_target": ""}
    assert is_exact_command_match(item_te, "Ippudu time entha?") is True
    # Live failure case MUST fail (no fuzzy pass!)
    assert is_exact_command_match(item_te, "How long") is False

    # Close typo / wrong target MUST fail (no fuzzy pass!)
    item_app = {"expected_intent": "open_app", "expected_target": "youtube"}
    assert is_exact_command_match(item_app, "YouTube open cheyyi") is True
    assert is_exact_command_match(item_app, "open youtub") is False
    assert is_exact_command_match(item_app, "open chrome") is False

    assert extract_intent_and_target("ByteSentinel project open cheyyi") == ("open_project", "bytesentinel")
    assert extract_intent_and_target("AiVideozz gurinchi search cheyyi") == ("search", "aivideozz")

    res = ModelBenchmarkResult(
        model="small",
        compute_type="int8",
        cpu_threads=8,
        total_samples=100,
        command_accuracy_pct=96.0,
        en_accuracy_pct=97.5,
        te_cs_accuracy_pct=95.0,
        wer_pct=4.2,
        latency_p50_ms=480.0,
        latency_p95_ms=710.0,
        peak_rss_mb=920.0,
        load_time_s=2.4,
        passes_accuracy_gate=True,
        passes_te_cs_gate=True,
        passes_latency_gate=True,
    )
    md = render_markdown_table([res])
    assert "`small`" in md
    assert "96.0%" in md
    assert "Acc:PASS" in md


# ---------------------------------------------------------------------------
# 3. Editable Personal Vocabulary Biasing
# ---------------------------------------------------------------------------

def test_vocab_loader_and_prompt_builder(tmp_path: Path):
    # Default committed config/stt_vocab.json contains required terms
    prompts = build_vocab_prompts(include_local_contacts=False)
    for term in ("Bujji", "ByteSentinel", "AiVideozz", "Hyderabad", "YouTube"):
        assert term in prompts.english_prompt
        assert term in prompts.hotwords
    for te_term in ("ippudu", "entha", "cheyyi", "aapu", "cheppu"):
        assert te_term in prompts.bilingual_prompt
        assert te_term in prompts.hotwords
    assert len(prompts.bilingual_prompt) <= 400
    assert len(prompts.hotwords) <= 350

    # User-editable override via BUJJI_STT_VOCAB_PATH
    custom = tmp_path / "my_vocab.json"
    custom.write_text(json.dumps({"projects": ["CustomProj"], "telugu_commands": ["cheppandi"]}), encoding="utf-8")
    with patch.dict("os.environ", {"BUJJI_STT_VOCAB_PATH": str(custom)}):
        vf = load_vocab_file()
        assert vf.projects == ["CustomProj"]
        p2 = build_vocab_prompts(include_local_contacts=False)
        assert "CustomProj" in p2.english_prompt
        assert "cheppandi" in p2.bilingual_prompt

    # Missing vocab file falls back safely without crashing
    assert "ByteSentinel" in load_vocab_file(tmp_path / "missing.json").projects


# ---------------------------------------------------------------------------
# 4. Three-Tier Confidence Policy & Structured Logging
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "conf,is_action,lang,expected_tier,expect_llm",
    [
        (0.90, True, "en", ConfidenceTier.ACT, True),
        (0.75, False, "te", ConfidenceTier.ACT, True),
        (0.65, True, "en", ConfidenceTier.ACT, True),          # safe known 'open youtube' >= 0.55 acts
        (0.60, True, "en", ConfidenceTier.ACT, True),          # safe known 'open youtube' >= 0.55 acts (S1)
        (0.60, True, "te", ConfidenceTier.ACT, True),          # safe known >= 0.55 acts (S1)
        (0.60, False, "en", ConfidenceTier.ANSWER, True),
        (0.55, False, "te", ConfidenceTier.ANSWER, True),
        (0.44, True, "te", ConfidenceTier.ASK_REPEAT, False),
        (0.36, False, "te", ConfidenceTier.ASK_REPEAT, False),
        (None, False, "en", ConfidenceTier.ASK_REPEAT, False),
    ],
)
def test_confidence_three_tiers_and_logging(conf, is_action, lang, expected_tier, expect_llm, caplog):
    sample_text = "open youtube" if is_action else "how is the weather today"
    with caplog.at_level("INFO", logger="bujji.stt.confidence"):
        dec = evaluate_confidence(
            conf,
            sample_text,
            language=lang,
            is_action=is_action,
            task_id="task-xyz",
            min_threshold=0.55,
            high_threshold=0.75,
        )
    assert dec.tier == expected_tier
    assert dec.should_call_llm is expect_llm
    assert any("task-xyz" in r.getMessage() and expected_tier.value in r.getMessage() for r in caplog.records)


def test_confidence_destructive_action_still_echo_confirms_at_065():
    dec = evaluate_confidence(
        0.65,
        "delete old files",
        language="en",
        is_action=True,
        task_id="task-del",
        min_threshold=0.55,
        high_threshold=0.75,
    )
    assert dec.tier == ConfidenceTier.ECHO_CONFIRM
    assert dec.should_call_llm is False


# ---------------------------------------------------------------------------
# 5. Silero VAD Fallback & Semantic Connector Extension
# ---------------------------------------------------------------------------

def test_silero_vad_fallback_and_connector_pause():
    vad = SileroVADAdapter(sample_rate=16000, prefer_silero=False)
    assert vad.engine_name == "energy"

    empty_res = vad.analyse(np.zeros(0, dtype=np.float32))
    assert empty_res.has_speech is False

    sr = 16000
    t = np.arange(int(0.2 * sr), dtype=np.float32) / float(sr)
    speech = (0.3 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    assert vad.analyse(speech, sample_rate=sr).has_speech is True

    assert vad.required_silence_s(0.8, "open youtube") == pytest.approx(0.8)
    assert vad.required_silence_s(0.8, "open youtube mariyu") == pytest.approx(1.4)
    assert vad.required_silence_s(0.8, "chrome kani") == pytest.approx(1.4)
    assert vad.required_silence_s(0.8, "tell me and") == pytest.approx(1.4)


# ---------------------------------------------------------------------------
# 6. Explicit Missing-Model Error (No Silent Downgrade)
# ---------------------------------------------------------------------------

def test_empty_whisper_model_env_raises_typed_error():
    from stt.config import STTConfig

    with patch.dict("os.environ", {"BUJJI_WHISPER_MODEL": "   "}):
        with pytest.raises(StreamingSTTError):
            STTConfig.from_env()


def test_voice_loop_pushes_transcript_and_echo_confirms_mid_conf_action():
    import voice_loop

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = "delete old files"
    fake_res.language = "en"
    fake_res.confidence = 0.62  # destructive mid-tier action -> ECHO_CONFIRM, no LLM call
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_llm = MagicMock()
    fake_orb = MagicMock()

    with patch.dict("os.environ", {"BUJJI_STT_MIN_CONFIDENCE": "0.55", "BUJJI_STT_HIGH_CONFIDENCE": "0.75"}), \
         patch.object(voice_loop, "_synthesize_speech_responsive", return_value=b"WAV") as mock_synth, \
         patch.object(voice_loop, "_deliver_audio"):
        ok = voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
            orb=fake_orb,
        )

    assert ok is True
    fake_orb.send_transcript.assert_called_once_with("delete old files", is_final=True, turn_id=1)
    fake_llm.generate.assert_not_called()
    assert "confirm" in mock_synth.call_args.kwargs["text"].lower()


def test_gitignore_excludes_eval_voice_audio():
    gi = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "evals/voice/audio/" in gi
    assert "*.wav" in gi
