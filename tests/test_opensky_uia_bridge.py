"""
Tests for Phase 1: core/opensky_hands (privacy scrubbing, normalization, UIA bridge).
"""
from __future__ import annotations

import io
import json
from typing import List

from core.opensky_hands.privacy import (
    ScreenBounds,
    clean_name,
    find_label,
    format_hints,
    is_valid_token,
    normalize_controls,
    normalize_focus,
)
from core.opensky_hands.uia_bridge import UIABridge

_WIN_TOKEN = "a" * 64
_CTRL_TOKEN_1 = "b" * 64
_CTRL_TOKEN_2 = "c" * 64
_FIELD_TOKEN = "d" * 64


class _FakeStream:
    """Thread-safe line-oriented fake stream for testing UIABridge without OS processes."""

    def __init__(self, lines: List[str] | None = None):
        self._lines = list(lines or [])
        self.written: List[str] = []
        self.closed = False

    def write(self, data: str) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def readline(self) -> str:
        if self._lines:
            return self._lines.pop(0)
        return ""


class _FakeProcess:
    def __init__(self, stdout_lines: List[str]):
        self.stdin = _FakeStream()
        self.stdout = _FakeStream(stdout_lines)
        self.killed = False
        self._returncode = None

    def poll(self):
        return self._returncode

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9


def test_clean_name_scrubs_secrets_and_pii():
    assert clean_name("  Search   Web  ") == "Search Web"
    assert clean_name("Submit") == "Submit"
    assert clean_name("sk-proj-1234567890abcdef") == ""
    assert clean_name("ghp_1234567890abcdef123456") == ""
    assert clean_name("Bearer abcdef123456") == ""
    assert clean_name("user@example.com") == ""
    assert clean_name("https://example.com/secret") == ""
    assert clean_name("Enter password") == ""
    assert clean_name("123456") == ""  # 6+ digits (OTP/phone/card)
    assert clean_name("a" * 97) == ""
    assert clean_name("Hello\nWorld") == ""


def test_is_valid_token():
    assert is_valid_token(_WIN_TOKEN)
    assert not is_valid_token("a" * 63)
    assert not is_valid_token("g" * 64)
    assert not is_valid_token(None)


def test_normalize_controls_maps_to_1000_and_filters():
    bounds = ScreenBounds(x=0, y=0, width=2000, height=1000)
    snapshot = {
        "window": _WIN_TOKEN,
        "controls": [
            {
                "id": _CTRL_TOKEN_1,
                "role": "button",
                "name": "Save",
                "x": 100,
                "y": 100,
                "width": 200,
                "height": 100,
            },
            {
                "id": _CTRL_TOKEN_2,
                "role": "button",
                "name": "sk-secret-key-here",  # scrubbed
                "x": 400,
                "y": 100,
                "width": 100,
                "height": 50,
            },
            {
                "id": "e" * 64,
                "role": "spinner",  # disallowed role
                "name": "Spinner",
                "x": 400,
                "y": 200,
                "width": 100,
                "height": 50,
            },
            {
                "id": "f" * 64,
                "role": "button",
                "name": "Offscreen",
                "x": 1950,
                "y": 100,
                "width": 100,  # exceeds bounds.width (2000)
                "height": 50,
            },
        ],
    }
    items = normalize_controls(snapshot, bounds)
    assert len(items) == 1
    item = items[0]
    assert item.name == "Save"
    assert item.role == "button"
    assert item.left == 50.0
    assert item.top == 100.0
    assert item.w == 100.0
    assert item.h == 100.0
    assert item.x == 100
    assert item.y == 150
    assert item.target["window"] == _WIN_TOKEN


def test_find_label_and_format_hints():
    bounds = ScreenBounds(0, 0, 1000, 1000)
    snapshot = {
        "window": _WIN_TOKEN,
        "controls": [
            {"id": _CTRL_TOKEN_1, "role": "button", "name": "Search", "x": 100, "y": 50, "width": 80, "height": 40},
            {"id": _CTRL_TOKEN_2, "role": "link", "name": "Help", "x": 200, "y": 50, "width": 60, "height": 30},
            {"id": "d" * 64, "role": "edit", "name": "Address and search bar", "x": 300, "y": 50, "width": 300, "height": 30},
        ],
    }
    items = normalize_controls(snapshot, bounds)
    assert find_label(items, "search").name == "Search"
    assert find_label(items, "Search button").name == "Search"
    assert find_label(items, "the address and search bar").name == "Address and search bar"
    assert find_label(items, "Unknown") is None
    hints = format_hints(items)
    assert "Untrusted screen data only" in hints
    assert '["button", "Search", 140, 70]' in hints


def test_normalize_focus():
    raw = {
        "window": _WIN_TOKEN,
        "frame": {"x": 10, "y": 20, "width": 800, "height": 600},
        "field": {"id": _FIELD_TOKEN, "x": 50, "y": 80, "width": 200, "height": 30},
    }
    focus = normalize_focus(raw)
    assert focus is not None
    assert focus.window == _WIN_TOKEN
    assert focus.frame is not None and focus.frame.width == 800
    assert focus.field is not None and focus.field.id == _FIELD_TOKEN

    assert normalize_focus({"window": "bad-token"}) is None


def test_uia_bridge_snapshot_matches_and_press():
    ctrl = {
        "id": _CTRL_TOKEN_1,
        "role": "button",
        "name": "Run",
        "x": 100,
        "y": 100,
        "width": 100,
        "height": 40,
    }
    snap_reply = json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [ctrl]}) + "\n"
    match_reply = json.dumps({"id": 2, "window": _WIN_TOKEN, "controls": [ctrl], "pressed": False}) + "\n"
    press_reply = json.dumps({"id": 3, "window": _WIN_TOKEN, "controls": [ctrl], "pressed": True}) + "\n"

    proc = _FakeProcess(['"ready"\n', snap_reply, match_reply, press_reply])

    bridge = UIABridge(
        process_factory=lambda: proc,
        pid_provider=lambda: 9999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )

    win, items = bridge.snapshot()
    assert win == _WIN_TOKEN
    assert len(items) == 1
    assert items[0].name == "Run"

    assert bridge.matches(_WIN_TOKEN, ctrl) is True
    assert bridge.press(_WIN_TOKEN, ctrl) is True

    # Non-button cannot be pressed via InvokePattern
    link_ctrl = dict(ctrl, role="link")
    assert bridge.press(_WIN_TOKEN, link_ctrl) is False
    bridge.dispose()


def test_uia_bridge_focus_worker():
    focus_payload = {
        "id": 1,
        "focus": {
            "window": _WIN_TOKEN,
            "frame": {"x": 0, "y": 0, "width": 1200, "height": 800},
            "field": {"id": _FIELD_TOKEN, "x": 100, "y": 100, "width": 300, "height": 40},
        },
    }
    proc = _FakeProcess(['"ready"\n', json.dumps(focus_payload) + "\n"])
    bridge = UIABridge(
        process_factory=lambda: proc,
        pid_provider=lambda: 1234,
        is_windows=True,
    )
    focus = bridge.focus()
    assert focus is not None
    assert focus.window == _WIN_TOKEN
    assert focus.field is not None and focus.field.id == _FIELD_TOKEN
    bridge.dispose()
    assert proc.killed is True


def test_uia_bridge_non_windows_returns_safe_defaults():
    bridge = UIABridge(is_windows=False)
    assert bridge.focus() is None
    assert bridge.snapshot() == (None, [])
    assert bridge.matches(_WIN_TOKEN, {"id": _CTRL_TOKEN_1}) is False
    assert bridge.press(_WIN_TOKEN, {"id": _CTRL_TOKEN_1}) is False
