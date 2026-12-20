"""
Tests for Phase 3: SafetyGuard, human takeover, focus lock, and pixel verification.
"""
from __future__ import annotations

import json
from typing import List

import pytest
from PIL import Image, ImageDraw

from actions.gui_navigator import gui_navigator
from core.gui_grounding import GroundingResult
from core.opensky_hands.guard import (
    HumanTakeoverError,
    SafetyGuard,
    TargetChangedError,
    focus_preserved,
    patches_match,
)
from core.opensky_hands.privacy import FocusInfo, Place, ScreenBounds
from core.opensky_hands.resolver import HybridTargetResolver, ResolvedTarget
from core.opensky_hands.uia_bridge import UIABridge

_WIN_A = "a" * 64
_WIN_B = "b" * 64
_FIELD_1 = "c" * 64
_FIELD_2 = "d" * 64
_CTRL_1 = "e" * 64


class _StubUIA:
    def __init__(self, focus_seq):
        self._seq = list(focus_seq)

    def focus(self):
        return self._seq.pop(0) if self._seq else None

    def press(self, window, control):
        return True


def test_patches_match_detects_identical_vs_changed():
    img1 = Image.new("RGB", (240, 108), "white")
    img2 = Image.new("RGB", (240, 108), "white")
    assert patches_match(img1, img2) is True

    draw = ImageDraw.Draw(img2)
    draw.rectangle([20, 20, 100, 80], fill="black")
    assert patches_match(img1, img2) is False
    assert patches_match(img1, None) is False


def test_focus_preserved_checks_window_and_field():
    f1 = FocusInfo(window=_WIN_A, field=Place(10, 10, 100, 30, id=_FIELD_1))
    f1_same = FocusInfo(window=_WIN_A, field=Place(10, 10, 100, 30, id=_FIELD_1))
    f_other_win = FocusInfo(window=_WIN_B, field=Place(10, 10, 100, 30, id=_FIELD_1))
    f_other_field = FocusInfo(window=_WIN_A, field=Place(10, 10, 100, 30, id=_FIELD_2))
    f_moved_field = FocusInfo(window=_WIN_A, field=Place(50, 10, 100, 30, id=_FIELD_1))

    assert focus_preserved(f1, f1_same) is True
    assert focus_preserved(f1, f_other_win) is False
    assert focus_preserved(f1, f_other_field) is False
    assert focus_preserved(f1, f_moved_field) is False
    assert focus_preserved(f1, None) is True


def test_safety_guard_human_takeover():
    cursor = [100, 100]
    guard = SafetyGuard(
        uia_bridge=_StubUIA([]),
        cursor_provider=lambda: (cursor[0], cursor[1]),
        patch_capturer=lambda x, y: Image.new("RGB", (240, 108), "white"),
        takeover_threshold_px=15,
    )
    guard.note_assistant_cursor(100, 100)
    assert guard.check_takeover() == (100, 100)

    # Small jitter (<= 15px) is allowed
    cursor[0] = 108
    assert guard.check_takeover() == (108, 100)

    # Large user mouse movement triggers HumanTakeoverError
    cursor[0] = 300
    with pytest.raises(HumanTakeoverError, match="You took control"):
        guard.check_takeover()


def test_safety_guard_focus_lock_aborts_on_window_switch():
    f_start = FocusInfo(window=_WIN_A, field=Place(10, 10, 100, 30, id=_FIELD_1))
    f_hijack = FocusInfo(window=_WIN_B, field=Place(10, 10, 100, 30, id=_FIELD_1))
    guard = SafetyGuard(
        uia_bridge=_StubUIA([f_start, f_hijack]),
        cursor_provider=lambda: (100, 100),
        patch_capturer=lambda x, y: None,
    )
    snap = guard.before("type")
    with pytest.raises(TargetChangedError, match="target changed"):
        guard.verify_focus_before_type(snap)


def test_safety_guard_post_action_no_change_blocks_duplicate_click():
    static_img = Image.new("RGB", (240, 108), "white")
    guard = SafetyGuard(
        uia_bridge=_StubUIA([]),
        cursor_provider=lambda: (200, 200),
        patch_capturer=lambda x, y: static_img,
    )
    snap = guard.before("click", 200, 200)
    note = guard.after(snap)
    assert "No visible change" in note
    assert guard.is_duplicate_failed_click("click", 201, 199) is True
    assert guard.is_duplicate_failed_click("click", 500, 500) is False


def test_gui_navigator_blocks_duplicate_failed_click_and_catches_takeover():
    static_img = Image.new("RGB", (240, 108), "white")
    ctrl = {"id": _CTRL_1, "role": "button", "name": "Save", "x": 200, "y": 100, "width": 80, "height": 40}

    class _StubResolver:
        def resolve(self, desc, window_query=None):
            return ResolvedTarget(
                grounding=GroundingResult(found=True, x=240, y=120, label="Save", element_type="button"),
                source="uia",
                uia_window=_WIN_A,
                uia_control=ctrl,
            )

    guard = SafetyGuard(
        uia_bridge=_StubUIA([]),
        cursor_provider=lambda: (240, 120),
        patch_capturer=lambda x, y: static_img,
    )

    first = gui_navigator(
        {"action": "click", "description": "Save"},
        resolver=_StubResolver(),
        uia_bridge=_StubUIA([]),
        guard=guard,
    )
    assert "No visible change" in first

    second = gui_navigator(
        {"action": "click", "description": "Save"},
        resolver=_StubResolver(),
        uia_bridge=_StubUIA([]),
        guard=guard,
    )
    assert "Blocked duplicate click" in second


def test_gui_navigator_resets_stale_cursor_between_separate_commands():
    ctrl = {"id": _CTRL_1, "role": "button", "name": "Save", "x": 200, "y": 100, "width": 80, "height": 40}

    class _StubResolver:
        def resolve(self, desc, window_query=None):
            return ResolvedTarget(
                grounding=GroundingResult(found=True, x=240, y=120, label="Save", element_type="button"),
                source="uia",
                uia_window=_WIN_A,
                uia_control=ctrl,
            )

    # Simulate user moved mouse far away (900, 900) since an earlier command at (100, 100)
    guard = SafetyGuard(
        uia_bridge=_StubUIA([]),
        cursor_provider=lambda: (900, 900),
        patch_capturer=lambda x, y: Image.new("RGB", (240, 108), "white"),
    )
    guard.note_assistant_cursor(100, 100)

    out = gui_navigator(
        {"action": "click", "description": "Save"},
        resolver=_StubResolver(),
        uia_bridge=_StubUIA([]),
        guard=guard,
    )
    # Must NOT raise "Paused · You took control" for normal movement between separate commands
    assert "You took control" not in out
    assert "invoked button natively via UIA" in out
