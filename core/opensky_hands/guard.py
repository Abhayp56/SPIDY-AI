"""
core/opensky_hands/guard.py — Action Safety Guard, Human Takeover & Pixel Verification.

Adapted from Opensky's `app/controls/guard.js` and `app/controls/review.js`:
  - Human Takeover Detection: detects if the user moved the physical mouse
    away from the assistant's last cursor position and yields immediately.
  - Focus Lock: binds `FocusInfo` (`window` + `field` ID) before typing and
    aborts if another window or input field steals keyboard focus.
  - Pixel-Patch Verification: crops a 240x108 region around target coordinates
    before and after an action to detect whether the screen actually changed
    and to break identical retry loops.
"""
from __future__ import annotations

import ctypes
import io
import math
import platform
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from PIL import Image, ImageChops

from core.opensky_hands.kill_switch import KillSwitch, get_kill_switch
from core.opensky_hands.privacy import FocusInfo, Place
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge


class HumanTakeoverError(RuntimeError):
    """Raised when the user moves the mouse or takes manual control."""


class TargetChangedError(RuntimeError):
    """Raised when foreground window or focused input field changes mid-action."""


@dataclass
class GuardSnapshot:
    """Pre-action state captured for post-action verification."""
    action: str
    x: Optional[int]
    y: Optional[int]
    cursor: Tuple[int, int]
    focus: Optional[FocusInfo]
    patch: Optional[Image.Image]


def _default_cursor_provider() -> Tuple[int, int]:
    """Return current physical cursor position (x, y)."""
    if platform.system() == "Windows":
        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    try:
        import pyautogui
        pos = pyautogui.position()
        return int(pos.x), int(pos.y)
    except Exception:
        return (0, 0)


def _default_patch_capturer(x: int, y: int, width: int = 240, height: int = 108) -> Optional[Image.Image]:
    """Capture a small RGB Pillow crop centered around (x, y)."""
    try:
        import mss

        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            left = max(int(mon["left"]), int(x - width // 2))
            top = max(int(mon["top"]), int(y - height // 2))
            right = min(int(mon["left"] + mon["width"]), left + width)
            bottom = min(int(mon["top"] + mon["height"]), top + height)
            w = max(1, right - left)
            h = max(1, bottom - top)
            shot = sct.grab({"left": left, "top": top, "width": w, "height": h})
            return Image.frombytes("RGB", shot.size, shot.rgb)
    except Exception:
        return None


def patches_match(a: Optional[Image.Image], b: Optional[Image.Image], tolerance: float = 0.5) -> bool:
    """
    Return True if two cropped patches are visually identical within `tolerance`
    mean absolute pixel difference (0-255 scale).
    """
    if a is None or b is None or a.size != b.size:
        return False
    diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    hist = diff.histogram()
    # Compute mean channel difference across R, G, B histograms (768 bins)
    total_pixels = a.size[0] * a.size[1] * 3
    if total_pixels <= 0:
        return False
    weighted_sum = sum((i % 256) * count for i, count in enumerate(hist))
    return (weighted_sum / total_pixels) <= tolerance


def _same_place(a: Optional[Place], b: Optional[Place]) -> bool:
    if a is None or b is None:
        return False
    return (
        abs(a.x - b.x) < 2.0
        and abs(a.y - b.y) < 2.0
        and abs(a.width - b.width) < 2.0
        and abs(a.height - b.height) < 2.0
    )


def focus_preserved(seen: Optional[FocusInfo], now: Optional[FocusInfo]) -> bool:
    """
    Verify that keyboard focus has not moved to another window or input field.
    If either reading is unavailable (None), returns True (unknown, do not false-abort).
    """
    if seen is None or now is None:
        return True
    if seen.window != now.window:
        return False
    if seen.field is not None and now.field is not None:
        if seen.field.id != now.field.id or not _same_place(seen.field, now.field):
            return False
    return True


class SafetyGuard:
    """
    Coordinates pre-action checks, human-takeover detection, focus locking,
    post-action screen-change verification, and duplicate-retry loop prevention.
    """

    def __init__(
        self,
        uia_bridge: Optional[UIABridge] = None,
        cursor_provider: Optional[Callable[[], Tuple[int, int]]] = None,
        patch_capturer: Optional[Callable[[int, int], Optional[Image.Image]]] = None,
        takeover_threshold_px: int = 16,
        kill_switch: Optional[KillSwitch] = None,
    ):
        self._uia = uia_bridge or get_uia_bridge()
        self._cursor = cursor_provider or _default_cursor_provider
        self._capture_patch = patch_capturer or _default_patch_capturer
        self._takeover_px = takeover_threshold_px
        self._kill_switch = kill_switch or get_kill_switch()
        self._expected_cursor: Optional[Tuple[int, int]] = None
        self._last_failed_sig: Optional[Tuple[str, int, int]] = None

    def reset(self) -> None:
        """Clear expected cursor and retry memory at the start of a new task."""
        self._kill_switch.reset()
        self._expected_cursor = None
        self._last_failed_sig = None

    def note_assistant_cursor(self, x: int, y: int) -> None:
        """Record where the assistant intentionally placed the cursor."""
        self._expected_cursor = (int(x), int(y))

    def check_takeover(self) -> Tuple[int, int]:
        """Raise KillSwitchTriggeredError or HumanTakeoverError if aborted."""
        self._kill_switch.check()
        cur = self._cursor()
        if self._expected_cursor is not None:
            dx = abs(cur[0] - self._expected_cursor[0])
            dy = abs(cur[1] - self._expected_cursor[1])
            if math.hypot(dx, dy) > self._takeover_px:
                raise HumanTakeoverError("Paused · You took control")
        return cur

    def is_duplicate_failed_click(self, action: str, x: int, y: int) -> bool:
        """Return True if this repeats the exact previous click that produced no visible change."""
        if not self._last_failed_sig:
            return False
        prev_action, px, py = self._last_failed_sig
        return prev_action == action and abs(px - x) < 5 and abs(py - y) < 5

    def before(self, action: str, x: Optional[int] = None, y: Optional[int] = None) -> GuardSnapshot:
        """Capture pre-action cursor, focus lock, and target pixel patch."""
        cur = self.check_takeover()
        focus = self._uia.focus() if action in ("type", "type_in", "press") else None
        patch = self._capture_patch(x, y) if (x is not None and y is not None) else None
        return GuardSnapshot(
            action=action,
            x=x,
            y=y,
            cursor=cur,
            focus=focus,
            patch=patch,
        )

    def verify_focus_before_type(self, snapshot: GuardSnapshot) -> None:
        """Ensure the target window/field is still focused right before sending keystrokes."""
        self.check_takeover()
        if snapshot.focus is None:
            return
        now = self._uia.focus()
        if not focus_preserved(snapshot.focus, now):
            raise TargetChangedError("Paused · The target changed. Ask again.")

    def verify_window_before_click(self, expected_window: Optional[str]) -> bool:
        """
        Return False if a popup or another window stole foreground focus since planning.
        Returns True if window matches or focus state is unavailable.
        """
        self.check_takeover()
        if not expected_window:
            return True
        now = self._uia.focus()
        if now is None:
            return True
        return now.window == expected_window

    def after(self, snapshot: GuardSnapshot) -> str:
        """
        Verify post-action visual change near (x, y).
        Returns a concise status note if no visible change was detected, or "".
        """
        if snapshot.x is None or snapshot.y is None or snapshot.patch is None:
            return ""
        time.sleep(0.06)
        after_patch = self._capture_patch(snapshot.x, snapshot.y)
        if patches_match(snapshot.patch, after_patch):
            if "click" in snapshot.action:
                self._last_failed_sig = (snapshot.action, snapshot.x, snapshot.y)
                return "No visible change near the click; do not repeat blindly."
            return "No visible change detected."
        self._last_failed_sig = None
        return ""


_GUARD_LOCK = threading.Lock()
_GUARD_INSTANCE: Optional[SafetyGuard] = None


def get_safety_guard() -> SafetyGuard:
    """Thread-safe singleton accessor for SafetyGuard."""
    global _GUARD_INSTANCE
    with _GUARD_LOCK:
        if _GUARD_INSTANCE is None:
            _GUARD_INSTANCE = SafetyGuard()
        return _GUARD_INSTANCE
