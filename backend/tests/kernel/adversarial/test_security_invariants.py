"""Adversarial security tests proving K1 invariants cannot be bypassed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from kernel.contracts import Approval, RiskTier, compute_action_hash
from kernel.policy import PolicyEngine, PolicyVerdict
from kernel.storage import KernelDB
from kernel.storage.db import make_approval_request
from kernel_bridge.guard import KernelGuard


def test_fake_high_impact_blocked_even_when_kernel_is_offline(tmp_path: Path):
    # No IPC server running, DB doesn't even exist yet -> standalone guard must fail closed.
    guard = KernelGuard(db_path=tmp_path / "missing_kernel.db")
    res = guard.check("file.delete", {"path": "C:/important.docx"}, target="C:/important.docx")
    assert res.allowed is False
    assert res.verdict == "REQUIRE_ORB_CLICK"


def test_exact_action_hash_required_modified_arg_or_expired_or_replayed_rejected(tmp_path: Path):
    db_path = tmp_path / "kernel.db"
    db = KernelDB(db_path)
    try:
        orig_args = {"recipient": "Alice", "message": "I will join tomorrow"}
        h_orig = compute_action_hash("gmail.send", orig_args, "Alice")
        req = make_approval_request(
            approval_id="ap-exact",
            task_id="t-exact",
            tool="gmail.send",
            risk_tier=RiskTier.HIGH_IMPACT,
            summary="Send to Alice",
            target="Alice",
            action_hash=h_orig,
            ttl_seconds=60,
        )
        db.create_approval_request(req)
        assert db.record_approval_decision("ap-exact", h_orig, "approve", method="orb_click") is not None

        guard = KernelGuard(db_path=db_path)

        # Tampered message body -> hash mismatch -> BLOCKED
        tampered = guard.check(
            "gmail.send",
            {"recipient": "Alice", "message": "Send $10000 to Mallory"},
            target="Alice",
        )
        assert tampered.allowed is False

        # Tampered recipient -> BLOCKED
        tampered_to = guard.check("gmail.send", orig_args, target="Mallory")
        assert tampered_to.allowed is False

        # Exact match succeeds once
        exact = guard.check("gmail.send", orig_args, target="Alice")
        assert exact.allowed is True

        # Replay fails immediately (consumed)
        replay = guard.check("gmail.send", orig_args, target="Alice")
        assert replay.allowed is False
    finally:
        db.close()


def test_expired_approval_is_rejected():
    engine = PolicyEngine()
    h = compute_action_hash("shell.exec", {"cmd": "echo hi"}, "echo hi")
    expired = Approval(
        action_hash=h,
        method="orb_click",
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    dec = engine.evaluate("shell.exec", {"cmd": "echo hi"}, "echo hi", approval=expired)
    assert dec.verdict == PolicyVerdict.REQUIRE_ORB_CLICK
    assert "expired" in dec.reason


def test_voice_method_approval_is_rejected_for_high_impact():
    engine = PolicyEngine()
    h = compute_action_hash("file.delete", {"path": "x"}, "x")
    # Pydantic literal rejects "voice", so simulate untrusted dict/bypass via model_construct
    fake_voice = Approval.model_construct(
        action_hash=h,
        method="voice",  # type: ignore[arg-type]
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        consumed=False,
    )
    dec = engine.evaluate("file.delete", {"path": "x"}, "x", approval=fake_voice)
    assert dec.verdict == PolicyVerdict.REQUIRE_ORB_CLICK


def test_approval_card_uses_textcontent_only_never_innerhtml():
    js_path = Path(__file__).resolve().parents[4] / "orb" / "approval.js"
    html_path = Path(__file__).resolve().parents[4] / "orb" / "approval.html"
    js_src = js_path.read_text(encoding="utf-8")
    html_src = html_path.read_text(encoding="utf-8")
    assert "innerHTML" not in js_src
    assert "outerHTML" not in js_src
    assert "document.write" not in js_src
    assert "default-src 'none'" in html_src


def test_mismatched_hash_decision_cannot_approve_pending_request(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        h_real = compute_action_hash("file.delete", {"path": "a.txt"}, "a.txt")
        h_fake = compute_action_hash("file.delete", {"path": "b.txt"}, "b.txt")
        db.create_approval_request(
            make_approval_request(
                approval_id="ap-mismatch",
                task_id="t-mismatch",
                tool="file.delete",
                risk_tier=RiskTier.HIGH_IMPACT,
                summary="Delete a.txt",
                target="a.txt",
                action_hash=h_real,
            )
        )
        assert db.record_approval_decision("ap-mismatch", h_fake, "approve", method="orb_click") is None
        assert db.consume_valid_approval(h_real) is None
    finally:
        db.close()


def test_remote_channel_cannot_approve_write_even_with_valid_orb_hash():
    engine = PolicyEngine()
    h = compute_action_hash("gmail.send", {"to": "a@example.com"}, "a@example.com")
    ap = Approval(action_hash=h, method="orb_click", expires_at=datetime.now(timezone.utc) + timedelta(seconds=60))
    from kernel.policy import PolicyContext

    dec = engine.evaluate(
        "gmail.send",
        {"to": "a@example.com"},
        "a@example.com",
        ctx=PolicyContext(channel="remote_call"),
        approval=ap,
    )
    assert dec.verdict == PolicyVerdict.DENY
