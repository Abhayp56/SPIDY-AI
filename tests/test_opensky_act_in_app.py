"""
Tests for ASTRA-style batched desktop execution:
  - UIABridge.fill_control() (ValuePattern + readback)
  - LoopGuard (LOOP_LIMIT & FAIL_LIMIT + harmless Escape exemption)
  - DesktopBatchEngine (read_window + batched act_in_app + Now showing output)
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import List

from actions.desktop_hands import TOOL
from core.action_loader import _validate
from core.gui_grounding import GroundingResult
from core.opensky_hands.act_in_app import DesktopBatchEngine
from core.opensky_hands.guard import SafetyGuard
from core.opensky_hands.kill_switch import KillSwitch
from core.opensky_hands.loop_guard import (
    LOOP_MESSAGE,
    STUCK_MESSAGE,
    LoopGuard,
)
from core.opensky_hands.preferences import get_speed_settings
from core.opensky_hands.privacy import FocusInfo, ScreenBounds
from core.opensky_hands.resolver import ResolvedTarget
from core.opensky_hands.uia_bridge import UIABridge

_WIN_TOKEN = "a" * 64
_WIN_POPUP = "b" * 64
_CTRL_BTN = "c" * 64
_CTRL_EDIT = "d" * 64


class _FakeStream:
    def __init__(self, lines: List[str]):
        self._lines = list(lines)

    def write(self, data: str) -> int:
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _FakeProcess:
    def __init__(self, lines: List[str]):
        self.stdin = _FakeStream([])
        self.stdout = _FakeStream(lines)

    def poll(self):
        return None

    def kill(self) -> None:
        pass


def test_loop_guard_limits_and_escape_exemption():
    lg = LoopGuard(loop_limit=3, fail_limit=3)
    args = {"target": "front", "steps": [{"do": "scroll", "direction": "down"}]}

    for _ in range(3):
        assert lg.check_before("act_in_app", args) is None
        lg.record_after("act_in_app", args, "same output", failed=False)

    # 4th identical unchanged call is refused
    assert lg.check_before("act_in_app", args) == LOOP_MESSAGE

    # Reset and test FAIL_LIMIT
    lg.reset()
    esc_args = {"target": "front", "steps": [{"do": "key", "key": "escape"}, {"do": "wait", "seconds": 0.2}]}
    fail_args = {"target": "front", "steps": [{"do": "click_text", "text": "Missing"}]}
    for _ in range(3):
        lg.record_after("act_in_app", fail_args, "err", failed=True)

    assert lg.check_before("act_in_app", fail_args) == STUCK_MESSAGE
    # Harmless escape is never blocked
    assert lg.check_before("act_in_app", esc_args) is None


def test_uia_bridge_fill_control_protocol():
    reply = json.dumps({"id": 1, "status": "value_pattern", "confirmed": True, "x": 300, "y": 150}) + "\n"
    proc = _FakeProcess(['"ready"\n', reply])
    uia = UIABridge(process_factory=lambda: proc, pid_provider=lambda: 999, is_windows=True)
    res = uia.fill_control("Search", "hello world")
    assert res["status"] == "value_pattern"
    assert res["confirmed"] is True
    assert res["x"] == 300
    uia.dispose()


def test_batch_engine_read_window_and_act_in_app():
    btn = {"id": _CTRL_BTN, "role": "button", "name": "Send", "x": 500, "y": 800, "width": 80, "height": 40}
    edit = {"id": _CTRL_EDIT, "role": "edit", "name": "Message", "x": 200, "y": 800, "width": 250, "height": 40}

    proc = _FakeProcess([
        '"ready"\n',
        # 1. read_window snapshot
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [edit, btn]}) + "\n",
        # 2. fill_control -> value_pattern confirmed
        json.dumps({"id": 2, "status": "value_pattern", "confirmed": True, "x": 325, "y": 820}) + "\n",
        # 3. click id=2 -> probe + press=True
        json.dumps({"id": 3, "window": _WIN_TOKEN, "controls": [btn], "pressed": True}) + "\n",
        # 4. post-action snapshot
        json.dumps({"id": 4, "window": _WIN_TOKEN, "controls": [edit, btn]}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    guard = SafetyGuard(
        uia_bridge=uia,
        cursor_provider=lambda: (100, 100),
        patch_capturer=lambda x, y: None,
        kill_switch=KillSwitch(),
    )
    engine = DesktopBatchEngine(
        uia_bridge=uia,
        guard=guard,
        loop_guard=LoopGuard(),
        speed_provider=lambda: get_speed_settings(lambda: {"speed_profile": "fast"}),
        fg_title_fn=lambda: "Claude - Google Chrome",
    )

    rw = engine.read_window()
    assert "Window: Claude - Google Chrome" in rw
    assert "1. [edit] Message" in rw
    assert "2. [button] Send" in rw

    out = engine.act_in_app([
        {"do": "fill", "field": "Message", "text": "Hello world"},
        {"do": "click", "id": 2},
    ])
    assert "filled 'Message' via UIA (confirmed)" in out
    assert "clicked 'Send' via UIA" in out
    assert "Now showing: Claude - Google Chrome" in out
    assert "Not confirmed" not in out
    uia.dispose()


def test_desktop_hands_tool_schema_valid():
    rec = _validate(SimpleNamespace(TOOL=TOOL), "desktop_hands.py")
    assert rec.valid is True, rec.error
