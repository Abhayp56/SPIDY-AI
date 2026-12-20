"""
Tests for Phase 4: Set-of-Mark numbered layout, NumberedControlsManager,
headless overlay safety, and desktop_hands action.
"""
from __future__ import annotations

import json
from typing import List

from PIL import Image

from types import SimpleNamespace

from actions.desktop_hands import TOOL, desktop_hands
from core.action_loader import _validate
from core.gui_grounding import GroundingResult
from core.opensky_hands.guard import SafetyGuard
from core.opensky_hands.numbers import (
    NumberedControlsManager,
    compute_badge_layout,
    parse_number_command,
)
from core.opensky_hands.privacy import ScreenBounds, normalize_controls
from core.opensky_hands.resolver import ResolvedTarget
from core.opensky_hands.uia_bridge import UIABridge
from ui_numbers import get_numbers_overlay
from ui_pointer import get_virtual_pointer

_WIN_TOKEN = "a" * 64
_CTRL_1 = "b" * 64
_CTRL_2 = "c" * 64


class _FakeStream:
    def __init__(self, lines: List[str] | None = None):
        self._lines = list(lines or [])
        self.written: List[str] = []

    def write(self, data: str) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _FakeProcess:
    def __init__(self, lines: List[str]):
        self.stdin = _FakeStream()
        self.stdout = _FakeStream(lines)

    def poll(self):
        return None

    def kill(self) -> None:
        pass


def test_parse_number_command():
    assert parse_number_command("show numbers") == "show"
    assert parse_number_command("Show the numbers.") == "show"
    assert parse_number_command("hide numbers") == "hide"
    assert parse_number_command("click 2") == 2
    assert parse_number_command("click number twenty-one") == 21
    assert parse_number_command("click 99") == 0
    assert parse_number_command("click", active=True) == 0
    assert parse_number_command("open downloads") is None


def test_compute_badge_layout_collision_free_and_capped():
    bounds = ScreenBounds(0, 0, 1000, 1000)
    raw = {
        "window": _WIN_TOKEN,
        "controls": [
            {"id": _CTRL_1, "role": "button", "name": "Back", "x": 100, "y": 100, "width": 80, "height": 30},
            {"id": _CTRL_2, "role": "button", "name": "Forward", "x": 220, "y": 100, "width": 80, "height": 30},
        ],
    }
    items = normalize_controls(raw, bounds)
    badges = compute_badge_layout(items, bounds)
    assert len(badges) == 2
    assert badges[0].number == 1
    assert badges[1].number == 2
    # Must not be at identical coordinates
    assert (badges[0].x, badges[0].y) != (badges[1].x, badges[1].y)


def test_numbered_controls_manager_show_click_and_clear():
    ctrl = {"id": _CTRL_1, "role": "button", "name": "Reload", "x": 100, "y": 100, "width": 80, "height": 30}
    uia_proc = _FakeProcess([
        '"ready"\n',
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [ctrl]}) + "\n",
        json.dumps({"id": 2, "window": _WIN_TOKEN, "controls": [ctrl], "pressed": True}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: uia_proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    guard = SafetyGuard(
        uia_bridge=uia,
        cursor_provider=lambda: (140, 115),
        patch_capturer=lambda x, y: Image.new("RGB", (240, 108), "white"),
    )

    shown = []
    hidden = []
    mgr = NumberedControlsManager(
        uia_bridge=uia,
        guard=guard,
        show_overlay=lambda b, bnd: shown.append(len(b)),
        hide_overlay=lambda: hidden.append(True),
        lifetime_sec=0,
    )

    out_show = mgr.show()
    assert "Showing 1 numbered controls" in out_show
    assert shown == [1]
    assert mgr.active is True

    out_click = mgr.click(1)
    assert "Clicked #1 'Reload' natively via UIA" in out_click
    assert mgr.active is False
    assert hidden == [True]


def test_desktop_hands_tool_and_action_loader_discovery():
    assert TOOL["name"] == "desktop_hands"
    rec = _validate(SimpleNamespace(TOOL=TOOL), "desktop_hands.py")
    assert rec.valid is True, rec.error

    pointed = []

    class _StubPointer:
        def point_at(self, x, y, tap=False):
            pointed.append((x, y, tap))

    class _StubResolver:
        def resolve(self, desc, window_query=None):
            return ResolvedTarget(
                grounding=GroundingResult(found=True, x=320, y=240, label="Search"),
                source="local_ocr",
            )

    res = desktop_hands(
        {"action": "point", "description": "Search"},
        resolver=_StubResolver(),
        pointer_overlay=_StubPointer(),
    )
    assert "Pointed to 'Search' at (320, 240) [via local_ocr]" in res
    assert pointed == [(320, 240, False)]


def test_overlays_safe_without_qapplication():
    assert get_numbers_overlay() is None
    assert get_virtual_pointer() is None
