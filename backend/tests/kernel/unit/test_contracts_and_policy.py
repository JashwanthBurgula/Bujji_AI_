"""Unit tests for K1 typed contracts, canonical hashing, and deterministic PolicyEngine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from kernel.contracts import (
    Approval,
    InvalidStateTransitionError,
    PlanStep,
    RiskTier,
    TaskState,
    Value,
    compute_action_hash,
    validate_transition,
)
from kernel.policy import PolicyContext, PolicyEngine, PolicyVerdict
from kernel.policy.tiers import ToolPolicyConfig, ToolPolicyEntry
from kernel.supervisor.assign import assign_role
from security.untrusted_text import UntrustedText


def test_action_hash_is_deterministic_and_sensitive_to_every_field():
    h1 = compute_action_hash("gmail.send", {"b": "2", "a": "hello"}, target="alice@example.com")
    h2 = compute_action_hash("GMAIL.SEND", {"a": "hello", "b": "2"}, target=" alice@example.com ")
    h_diff_arg = compute_action_hash("gmail.send", {"a": "hello!", "b": "2"}, target="alice@example.com")
    h_diff_target = compute_action_hash("gmail.send", {"a": "hello", "b": "2"}, target="mallory@example.com")

    assert h1 == h2
    assert len(h1) == 64
    assert h1 != h_diff_arg
    assert h1 != h_diff_target


def test_policy_safe_and_unknown_fail_closed():
    engine = PolicyEngine()
    safe = engine.evaluate("datetime", {"q": "time"})
    assert safe.verdict == PolicyVerdict.ALLOW
    assert safe.effective_risk == RiskTier.SAFE

    unknown = engine.evaluate("mystery.nuke_everything", {"x": "1"})
    assert unknown.verdict == PolicyVerdict.DENY
    assert unknown.effective_risk == RiskTier.HIGH_IMPACT


def test_policy_decision_b_verified_vs_first_time_recipient():
    engine = PolicyEngine()

    # First-time/unverified recipient -> HIGH_IMPACT Orb click required
    first_time = engine.evaluate(
        "whatsapp.send",
        {"recipient": "Stranger", "message": "hi"},
        target="Stranger",
        ctx=PolicyContext(recipient_verified=False, confirm_comms=False),
    )
    assert first_time.verdict == PolicyVerdict.REQUIRE_ORB_CLICK
    assert first_time.effective_risk == RiskTier.HIGH_IMPACT

    # Verified canonical contact with BUJJI_CONFIRM_COMMS=false -> ALLOW (Decision B)
    verified_direct = engine.evaluate(
        "whatsapp.send",
        {"recipient": "Mom", "message": "On my way"},
        target="Mom",
        ctx=PolicyContext(recipient_verified=True, confirm_comms=False),
    )
    assert verified_direct.verdict == PolicyVerdict.ALLOW
    assert verified_direct.effective_risk == RiskTier.VERIFIED_COMMS

    # Verified canonical contact with BUJJI_CONFIRM_COMMS=true -> ASK_VOICE
    verified_confirm = engine.evaluate(
        "whatsapp.send",
        {"recipient": "Mom", "message": "On my way"},
        target="Mom",
        ctx=PolicyContext(recipient_verified=True, confirm_comms=True),
    )
    assert verified_confirm.verdict == PolicyVerdict.ASK_VOICE


def test_strict_comms_profile_forces_orb_click_even_for_verified():
    strict_cfg = ToolPolicyConfig(
        verified_comms_require_click=True,
        tools={"whatsapp.send": ToolPolicyEntry(risk=RiskTier.VERIFIED_COMMS)},
    )
    engine = PolicyEngine(policy=strict_cfg)
    dec = engine.evaluate(
        "whatsapp.send",
        {"recipient": "Mom", "message": "hi"},
        target="Mom",
        ctx=PolicyContext(recipient_verified=True, confirm_comms=False),
    )
    assert dec.verdict == PolicyVerdict.REQUIRE_ORB_CLICK


def test_llm_supplied_risk_never_downgrades_policy():
    engine = PolicyEngine()
    step = PlanStep(
        step_id="s1",
        tool="file.delete",
        args={"path": Value(data="important.txt", source="user")},
        target="important.txt",
        risk=RiskTier.SAFE,  # Hostile / buggy LLM tries to claim SAFE
    )
    dec = engine.evaluate_step(step)
    assert dec.verdict == PolicyVerdict.REQUIRE_ORB_CLICK
    assert dec.effective_risk == RiskTier.HIGH_IMPACT


def test_untrusted_provenance_escalates_sensitive_args_to_high_impact():
    engine = PolicyEngine()
    dec_val = engine.evaluate(
        "browser.research",
        {"url": Value(data="https://evil.example/exfil", source="web")},
        target="https://evil.example/exfil",
    )
    assert dec_val.verdict == PolicyVerdict.REQUIRE_ORB_CLICK
    assert "web" in dec_val.provenance_warning

    dec_ut = engine.evaluate(
        "browser.research",
        {"url": UntrustedText("https://evil.example/exfil", provenance="email")},
        target="https://evil.example/exfil",
    )
    assert dec_ut.verdict == PolicyVerdict.REQUIRE_ORB_CLICK
    assert "email" in dec_ut.provenance_warning


def test_remote_and_schedule_channels_deny_all_writes():
    engine = PolicyEngine()
    for ch in ("remote_call", "schedule"):
        assert engine.evaluate("datetime", {}, ctx=PolicyContext(channel=ch)).verdict == PolicyVerdict.ALLOW
        assert engine.evaluate("desktop.act", {}, ctx=PolicyContext(channel=ch)).verdict == PolicyVerdict.DENY
        assert (
            engine.evaluate(
                "whatsapp.send",
                {"recipient": "Mom", "message": "hi"},
                target="Mom",
                ctx=PolicyContext(channel=ch, recipient_verified=True, confirm_comms=False),
            ).verdict
            == PolicyVerdict.DENY
        )


def test_valid_orb_click_approval_unlocks_matching_action_hash_only():
    engine = PolicyEngine()
    args = {"path": "temp.log"}
    target = "temp.log"
    h = compute_action_hash("file.delete", args, target)
    future = datetime.now(timezone.utc) + timedelta(seconds=60)
    ok = engine.evaluate(
        "file.delete",
        args,
        target,
        approval=Approval(action_hash=h, method="orb_click", expires_at=future),
    )
    assert ok.verdict == PolicyVerdict.ALLOW


def test_state_transitions_and_role_assignment():
    validate_transition(TaskState.QUEUED, TaskState.PLANNING)
    validate_transition(TaskState.EXECUTING, TaskState.NEEDS_RECONCILE)
    with pytest.raises(InvalidStateTransitionError):
        validate_transition(TaskState.DONE, TaskState.EXECUTING)

    assert assign_role("Reply to the Oracle email") == "comms"
    assert assign_role("Add interview to my calendar") == "web_schedule"
    assert assign_role("Fix this bug in VS Code") == "desktop"
