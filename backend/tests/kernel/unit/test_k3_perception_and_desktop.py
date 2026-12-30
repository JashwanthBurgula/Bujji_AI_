"""K3 tests: L0–L2 perception, fail-closed blocklist, Orb eye state, and Desktop Agent Presentation Mode."""

from __future__ import annotations

from actions.app_launcher import _KNOWN_APPS
from kernel.agents.desktop import DesktopAgent
from kernel.contracts import TaskRequest, TaskRecord
from kernel.perception import ActiveWindowInfo, BlocklistChecker, ScreenPerceptionService
from kernel.perception.uia import L1Snapshot


def test_blocklist_blocks_passwords_banking_incognito_even_at_l0():
    checker = BlocklistChecker()
    samples = [
        ActiveWindowInfo(hwnd=1, app_name="1password", process_name="1password.exe", window_title="Vault"),
        ActiveWindowInfo(hwnd=2, app_name="chrome", process_name="chrome.exe", window_title="HDFC NetBanking - Login"),
        ActiveWindowInfo(hwnd=3, app_name="msedge", process_name="msedge.exe", window_title="Secret - InPrivate"),
        ActiveWindowInfo(hwnd=4, app_name="chrome", process_name="chrome.exe", window_title="Docs", is_password_field=True),
        ActiveWindowInfo(hwnd=5, app_name="consent", process_name="consent.exe", window_title="User Account Control"),
    ]
    for win in samples:
        svc = ScreenPerceptionService(blocklist=checker, window_probe=lambda w=win: w)
        snap, raw = svc.capture_l0("t-block")
        assert snap.blocked is True
        assert raw is None
        assert snap.window_title == ""
        assert snap.app_name == ""
        assert snap.hwnd is None
        assert "protected window" in svc.describe_active_window("t-block").lower()


def test_three_normal_apps_described_accurately_and_local_only():
    apps = [
        ActiveWindowInfo(hwnd=10, app_name="POWERPNT", process_name="POWERPNT.EXE", window_title="Demo.pptx - PowerPoint"),
        ActiveWindowInfo(hwnd=11, app_name="Code", process_name="Code.exe", window_title="runtime.py - Visual Studio Code"),
        ActiveWindowInfo(hwnd=12, app_name="chrome", process_name="chrome.exe", window_title="GitHub - Bujji_AI"),
    ]
    for win in apps:
        svc = ScreenPerceptionService(window_probe=lambda w=win: w)
        snap, _ = svc.capture_l0("t-desc")
        assert snap.blocked is False
        assert snap.left_device is False
        desc = svc.describe_active_window("t-desc")
        assert win.app_name in desc
        assert win.window_title in desc


def test_l1_eye_indicator_and_password_field_scrubbing():
    eye_events = []

    class _FakeOrb:
        def send_eye_state(self, active: bool, level: str = "L0", reason: str = "") -> None:
            eye_events.append((active, level))

    win = ActiveWindowInfo(hwnd=20, app_name="chrome", process_name="chrome.exe", window_title="Portal")
    svc = ScreenPerceptionService(
        window_probe=lambda: win,
        uia_probe=lambda _hwnd: L1Snapshot(hwnd=_hwnd, has_password_field=True),
        orb=_FakeOrb(),
    )
    snap, l1 = svc.inspect_l1("t-l1")
    assert snap.blocked is True
    assert l1 is None
    assert eye_events == [(True, "L1"), (False, "L1")]


def test_desktop_agent_presentation_mode_powerpoint_and_slides():
    pressed = []
    ppt = ActiveWindowInfo(hwnd=99, app_name="POWERPNT", process_name="POWERPNT.EXE", window_title="Pitch.pptx - PowerPoint")
    svc = ScreenPerceptionService(window_probe=lambda: ppt)
    agent = DesktopAgent(perception=svc, key_sender=lambda k: (pressed.append(k) or True))

    for utter, expected_key in [
        ("start presentation", "f5"),
        ("Bujji next", "right"),
        ("next slide", "right"),
        ("back", "left"),
        ("first slide", "home"),
        ("final slide", "end"),
        ("end presentation", "esc"),
    ]:
        req = TaskRequest(task_id="t-pres", utterance=utter, owner_role="desktop")
        out = agent.execute_sync(TaskRecord(task_id=req.task_id, utterance=req.utterance, owner_role="desktop"))
        assert out.verified is True
        assert pressed[-1] == expected_key

    # Google Slides also works
    pressed.clear()
    gslides = ActiveWindowInfo(hwnd=100, app_name="chrome", process_name="chrome.exe", window_title="Q4 Deck - Google Slides")
    g_agent = DesktopAgent(
        perception=ScreenPerceptionService(window_probe=lambda: gslides),
        key_sender=lambda k: (pressed.append(k) or True),
    )
    out = g_agent.execute_sync(TaskRecord(task_id="t-gs", utterance="Bujji, next", owner_role="desktop"))
    assert out.verified is True
    assert pressed == ["right"]


def test_desktop_agent_refuses_keys_when_not_presentation_or_stale_or_blocked():
    pressed = []

    # 1. Notepad active -> refuse to hit Right arrow
    notepad = ActiveWindowInfo(hwnd=50, app_name="notepad", process_name="notepad.exe", window_title="notes.txt")
    agent_np = DesktopAgent(
        perception=ScreenPerceptionService(window_probe=lambda: notepad),
        key_sender=lambda k: (pressed.append(k) or True),
    )
    out_np = agent_np.execute_sync(TaskRecord(task_id="t-np", utterance="Bujji next", owner_role="desktop"))
    assert out_np.verified is False and out_np.error == "not_in_presentation"
    assert pressed == []

    # 2. Active window flips before keypress -> stale snapshot blocks key
    state = {"calls": 0}

    def _flipping_probe():
        state["calls"] += 1
        if state["calls"] == 1:
            return ActiveWindowInfo(hwnd=60, app_name="POWERPNT", process_name="POWERPNT.EXE", window_title="Deck.pptx")
        return ActiveWindowInfo(hwnd=61, app_name="chrome", process_name="chrome.exe", window_title="Other Tab")

    agent_stale = DesktopAgent(
        perception=ScreenPerceptionService(window_probe=_flipping_probe),
        key_sender=lambda k: (pressed.append(k) or True),
    )
    out_stale = agent_stale.execute_sync(TaskRecord(task_id="t-st", utterance="Bujji next", owner_role="desktop"))
    assert out_stale.verified is False and out_stale.error == "stale_window"
    assert pressed == []

    # 3. Banking window active -> blocked
    bank = ActiveWindowInfo(hwnd=70, app_name="chrome", process_name="chrome.exe", window_title="ICICI NetBanking")
    agent_bank = DesktopAgent(
        perception=ScreenPerceptionService(window_probe=lambda: bank),
        key_sender=lambda k: (pressed.append(k) or True),
    )
    out_bank = agent_bank.execute_sync(TaskRecord(task_id="t-bk", utterance="Bujji next", owner_role="desktop"))
    assert out_bank.verified is False and out_bank.error == "blocked_window"
    assert pressed == []


def test_ppt_aliases_registered_in_app_launcher():
    assert _KNOWN_APPS["ppt"] == ("exe", "powerpnt.exe")
    assert _KNOWN_APPS["power point"] == ("exe", "powerpnt.exe")
    assert _KNOWN_APPS["powerpoint"] == ("exe", "powerpnt.exe")
