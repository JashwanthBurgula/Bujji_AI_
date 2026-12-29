"""Contract tests for authenticated localhost IPC, ToolRouter guard hook, and Orb bridge auth."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from kernel.ipc.auth import generate_ipc_token
from kernel.main import AgentKernelService
from kernel.storage import KernelDB
from kernel_bridge.client import KernelClient
from orb_bridge import OrbBridge, _origin_allowed
from tools.registry import Tool, ToolRouter


def test_ipc_rejects_bad_token_and_accepts_valid_token(tmp_path: Path):
    token = generate_ipc_token()
    db = KernelDB(tmp_path / "kernel.db")

    async def _run():
        svc = AgentKernelService(db=db, host="127.0.0.1", port=0, token=token)
        await svc.start()
        try:
            port = svc.server.bound_port

            def _call(client: KernelClient, op: str, payload=None):
                return client.request(op, payload)

            bad = await asyncio.to_thread(_call, KernelClient(port=port, token="wrong-token"), "health")
            assert bad["ok"] is False and bad["error"] == "unauthorized"

            good_client = KernelClient(port=port, token=token)
            health = await asyncio.to_thread(_call, good_client, "health")
            assert health["ok"] is True and health["data"]["status"] == "ok"

            sub = await asyncio.to_thread(
                _call, good_client, "submit_task", {"utterance": "Reply to Oracle mail"}
            )
            assert sub["ok"] is True and sub["data"]["owner_role"] == "comms"
            tid = sub["data"]["task_id"]

            cancel = await asyncio.to_thread(_call, good_client, "cancel_task", {"task_id": tid})
            assert cancel["ok"] is True and cancel["data"]["cancelled"] is True
        finally:
            await svc.stop()

    asyncio.run(_run())


def test_tool_router_guard_flag_off_is_identical_and_on_blocks_high_impact(monkeypatch):
    called = {"count": 0}

    def _boom(_text: str) -> str:
        called["count"] += 1
        return "EXECUTED"

    router = ToolRouter()
    router.register(Tool(name="autonomous_os", description="os", keywords=[r"delete"], handler=_boom, priority=32))

    # Flag OFF -> identical baseline behavior
    monkeypatch.setenv("BUJJI_KERNEL_GUARD", "false")
    res_off = router.route("delete all temp files")
    assert res_off == ("autonomous_os", "EXECUTED")
    assert called["count"] == 1

    # Flag ON -> blocked before handler runs
    monkeypatch.setenv("BUJJI_KERNEL_GUARD", "true")
    res_on = router.route("delete all temp files")
    assert res_on is not None
    assert "Blocked by safety policy" in res_on[1]
    assert called["count"] == 1


def test_orb_bridge_origin_token_and_bidirectional_inbound(monkeypatch):
    assert _origin_allowed("") is True
    assert _origin_allowed("file://") is True
    assert _origin_allowed("http://127.0.0.1:8765") is True
    assert _origin_allowed("https://evil.example") is False

    monkeypatch.setenv("BUJJI_ORB_AUTH", "true")
    monkeypatch.setenv("BUJJI_ORB_TOKEN", "tok-secret-123")
    received = []
    bridge = OrbBridge(enabled=False)
    bridge.set_inbound_handler(received.append)

    class _FakeReq:
        def __init__(self, origin: str, path: str):
            self.headers = {"Origin": origin}
            self.path = path

    class _FakeWS:
        def __init__(self, origin: str, path: str):
            self.request = _FakeReq(origin, path)

    assert bridge._authorize_client(_FakeWS("https://evil.example", "/?token=tok-secret-123")) == (
        False,
        "forbidden_origin",
    )
    assert bridge._authorize_client(_FakeWS("file://", "/")) == (False, "missing_token")
    assert bridge._authorize_client(_FakeWS("file://", "/?token=bad")) == (False, "invalid_token")
    assert bridge._authorize_client(_FakeWS("file://", "/?token=tok-secret-123")) == (True, "ok")

    valid_hash = "a" * 64
    bridge._handle_inbound_message(
        json.dumps({"type": "approval.decision", "approval_id": "ap1", "action_hash": valid_hash, "decision": "approve"})
    )
    assert len(received) == 1 and received[0]["decision"] == "approve"

    # Malformed short hash ignored
    bridge._handle_inbound_message(
        json.dumps({"type": "approval.decision", "approval_id": "ap1", "action_hash": "short", "decision": "approve"})
    )
    assert len(received) == 1
