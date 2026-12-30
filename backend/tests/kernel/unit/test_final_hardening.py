"""Tests for PKCE OAuth login helper, kernel hotkey approval wiring, and exact caller-ID matching."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from calls.remote_companion import IncomingCallDetector, RemoteCompanionConfig
from kernel.adapters.google.oauth_login import build_auth_url, generate_pkce_pair, verify_oauth_state
from kernel.contracts import RiskTier, compute_action_hash
from kernel.main import AgentKernelService
from kernel.storage import KernelDB
from kernel.storage.db import make_approval_request


def test_pkce_pair_and_oauth_state_verification():
    verifier, challenge = generate_pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    assert challenge == expected
    assert len(verifier) >= 43

    url = build_auth_url(
        client_id="cid-123",
        redirect_uri="http://127.0.0.1:9999/callback",
        scopes=("https://www.googleapis.com/auth/gmail.readonly",),
        state="st-abc",
        code_challenge=challenge,
    )
    assert "code_challenge_method=S256" in url
    assert "state=st-abc" in url
    assert verify_oauth_state("st-abc", "st-abc") is True
    assert verify_oauth_state("st-abc", "st-wrong") is False
    assert verify_oauth_state("st-abc", None) is False


def test_kernel_hotkey_approve_latest_pending(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        svc = AgentKernelService(db=db, token="tok-123")
        assert svc.approve_latest_pending() is False
        h = compute_action_hash("file.delete", {"path": "x.tmp"}, "x.tmp")
        db.create_approval_request(
            make_approval_request(
                approval_id="ap-hk",
                task_id="t-hk",
                tool="file.delete",
                risk_tier=RiskTier.HIGH_IMPACT,
                summary="Delete x.tmp",
                target="x.tmp",
                action_hash=h,
            )
        )
        assert svc.approve_latest_pending() is True
        approved = db.consume_valid_approval(h)
        assert approved is not None and approved.method == "hotkey"
    finally:
        db.close()


def test_remote_companion_caller_id_rejects_spoofed_substrings():
    det = IncomingCallDetector(
        RemoteCompanionConfig(authorized_callers=["Bunny", "9441234567"])
    )
    # Legitimate matches (exact word with emoji, or exact last-10 phone digits)
    assert det.is_authorized_caller("Bunny") is True
    assert det.is_authorized_caller("Bunny @🖤🖤") is True
    assert det.is_authorized_caller("+91 94412 34567") is True

    # Spoofed substrings MUST be rejected
    assert det.is_authorized_caller("Bunny Scammer") is False
    assert det.is_authorized_caller("Bun") is False
    assert det.is_authorized_caller("94412") is False
    assert det.is_authorized_caller("+91 94412 34567 999") is False
