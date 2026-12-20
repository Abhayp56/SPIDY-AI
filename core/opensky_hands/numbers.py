"""
core/opensky_hands/numbers.py — Set-of-Mark Numbered Controls Layout & Manager.

Adapted from Opensky's `app/controls/numbers.js`:
  - Places numbered badges (1-48) beside each UIA control when space permits
    (left -> right -> bottom -> top) so the control's label stays readable,
    falling back to the top-left corner when crowded.
  - Auto-expires active numbers after 20 seconds so stale badges are never clicked.
  - Parses voice/text commands like "show numbers", "hide numbers", "click 2",
    and "click twenty one".
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple, Union

from core.opensky_hands.guard import HumanTakeoverError, SafetyGuard, get_safety_guard
from core.opensky_hands.privacy import ControlItem, ScreenBounds
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge

MAX_BADGES = 48
DEFAULT_LIFETIME_SEC = 20.0
_HALF = 14

_WORDS: List[str] = (
    "zero one two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
for _tens in ("twenty", "thirty", "forty"):
    _WORDS.append(_tens)
    _WORDS.extend(f"{_tens} {_WORDS[i]}" for i in range(1, 10))


@dataclass(frozen=True)
class BadgePoint:
    """Screen-pixel position and 1-based index for a single numbered badge."""
    number: int
    x: int
    y: int
    item: ControlItem


def parse_number_command(text: str, active: bool = False) -> Optional[Union[str, int]]:
    """
    Parse a Set-of-Mark command.

    Returns:
      - "show" for "show numbers"
      - "hide" for "hide numbers"
      - int (1..48) for "click 2" / "click number two"
      - 0 when a malformed click-number command should be rejected locally
      - None when the text is not a number command
    """
    if not isinstance(text, str):
        return None
    cleaned = re.sub(r"[.!?]+$", "", text.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    if re.match(r"^show (?:the )?numbers$", cleaned):
        return "show"
    if re.match(r"^hide (?:the )?numbers$", cleaned):
        return "hide"
    m = re.match(r"^click (?:number )?(.+)$", cleaned)
    if not m:
        return 0 if (active and cleaned == "click") else None
    val = m.group(1).replace("-", " ").strip()
    if re.match(r"^[1-9]\d?$", val):
        idx = int(val)
        return idx if 1 <= idx <= MAX_BADGES else 0
    if val in _WORDS:
        idx = _WORDS.index(val)
        return idx if 1 <= idx <= MAX_BADGES else 0
    if active or re.match(r"^(?:number\b|[+\-#]?\d|(?:fifty|sixty|seventy|eighty|ninety)\b)", val):
        return 0
    return None


def compute_badge_layout(
    items: List[ControlItem],
    bounds: ScreenBounds,
    limit: int = MAX_BADGES,
) -> List[BadgePoint]:
    """
    Compute collision-free pixel positions for numbered control badges.
    """
    w_px = int(bounds.width)
    h_px = int(bounds.height)
    if w_px <= 0 or h_px <= 0 or not items:
        return []

    ordered = sorted(items, key=lambda c: (c.top, c.left))
    rects = [
        (
            (c.left * w_px) / 1000.0,
            (c.top * h_px) / 1000.0,
            ((c.left + c.w) * w_px) / 1000.0,
            ((c.top + c.h) * h_px) / 1000.0,
        )
        for c in ordered
    ]

    placed: List[Tuple[int, int]] = []
    badges: List[BadgePoint] = []

    def _crowded(px: float, py: float) -> bool:
        return any(abs(p[0] - px) < 33 and abs(p[1] - py) < 32 for p in placed)

    def _free(px: float, py: float) -> bool:
        if (
            px < _HALF + 2
            or py < _HALF + 2
            or px > w_px - _HALF - 2
            or py > h_px - _HALF - 2
            or _crowded(px, py)
        ):
            return False
        return not any(
            px + _HALF > r[0] and px - _HALF < r[2] and py + _HALF > r[1] and py - _HALF < r[3]
            for r in rects
        )

    for idx, item in enumerate(ordered):
        left, top, right, bottom = rects[idx]
        mid_y = (top + bottom) / 2.0
        mid_x = (left + right) / 2.0
        candidates = (
            (left - _HALF - 5, mid_y),
            (right + _HALF + 5, mid_y),
            (mid_x, bottom + _HALF + 3),
            (mid_x, top - _HALF - 3),
        )
        chosen = next((c for c in candidates if _free(c[0], c[1])), None)
        if chosen is not None:
            bx, by = round(chosen[0]), round(chosen[1])
        else:
            bx = round(max(_HALF + 2, min(w_px - _HALF - 2, left)))
            by = round(max(_HALF + 2, min(h_px - _HALF - 2, top)))
            if _crowded(bx, by):
                continue

        placed.append((bx, by))
        badges.append(
            BadgePoint(
                number=len(badges) + 1,
                x=int(bounds.x + bx),
                y=int(bounds.y + by),
                item=item,
            )
        )
        if len(badges) >= limit:
            break

    return badges


class NumberedControlsManager:
    """Manages Set-of-Mark numbered badges and deterministic click-by-number."""

    def __init__(
        self,
        uia_bridge: Optional[UIABridge] = None,
        guard: Optional[SafetyGuard] = None,
        show_overlay: Optional[Callable[[List[BadgePoint], ScreenBounds], None]] = None,
        hide_overlay: Optional[Callable[[], None]] = None,
        click_fallback: Optional[Callable[[int, int], None]] = None,
        lifetime_sec: float = DEFAULT_LIFETIME_SEC,
    ):
        self._uia = uia_bridge or get_uia_bridge()
        self._guard = guard or get_safety_guard()
        self._show_overlay = show_overlay
        self._hide_overlay = hide_overlay
        self._click_fallback = click_fallback or self._default_click
        self._lifetime_sec = lifetime_sec
        self._lock = threading.Lock()
        self._badges: List[BadgePoint] = []
        self._timer: Optional[threading.Timer] = None

    @staticmethod
    def _default_click(x: int, y: int) -> None:
        import pyautogui
        pyautogui.moveTo(x, y, duration=0.18)
        time.sleep(0.04)
        pyautogui.click(x, y)

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._badges)

    def current_badges(self) -> List[BadgePoint]:
        with self._lock:
            return list(self._badges)

    def show(self) -> str:
        """Snapshot foreground UIA controls, lay out numbered badges, and display overlay."""
        bounds = self._uia._bounds_provider()  # noqa: SLF001
        win_token, items = self._uia.snapshot(bounds=bounds)
        if not win_token or not items:
            self.clear()
            return "No clickable controls found in the active window."

        badges = compute_badge_layout(items, bounds)
        if not badges:
            self.clear()
            return "Could not place numbered badges for the active window."

        with self._lock:
            self._cancel_timer_locked()
            self._badges = badges
            if self._lifetime_sec > 0:
                self._timer = threading.Timer(self._lifetime_sec, self.clear)
                self._timer.daemon = True
                self._timer.start()

        if self._show_overlay:
            self._show_overlay(badges, bounds)

        preview = ", ".join(f"{b.number}: {b.item.name}" for b in badges[:8])
        more = f" (+{len(badges) - 8} more)" if len(badges) > 8 else ""
        return f"Showing {len(badges)} numbered controls: {preview}{more}."

    def clear(self) -> str:
        """Hide any active numbered badges."""
        with self._lock:
            self._cancel_timer_locked()
            had = bool(self._badges)
            self._badges = []
        if self._hide_overlay:
            self._hide_overlay()
        return "Numbers hidden." if had else "No numbers were active."

    def click(self, number: int) -> str:
        """Click the control assigned to `number` (1-based) and hide the overlay."""
        with self._lock:
            badges = list(self._badges)

        if not badges:
            return "No numbers are currently shown. Say 'show numbers' first."
        if number < 1 or number > len(badges):
            return f"Number {number} is out of range (1-{len(badges)})."

        badge = badges[number - 1]
        item = badge.item
        bounds = self._uia._bounds_provider()  # noqa: SLF001
        cx = int(bounds.x + (item.x * bounds.width) / 1000.0)
        cy = int(bounds.y + (item.y * bounds.height) / 1000.0)

        self.clear()

        try:
            snap = self._guard.before("click", cx, cy)
            win = item.target.get("window")
            ctrl = item.target.get("control")
            if (
                win
                and ctrl
                and ctrl.get("role") == "button"
                and self._uia.press(win, ctrl)
            ):
                note = self._guard.after(snap)
                suffix = f" ({note})" if note else ""
                return f"Clicked #{number} '{item.name}' natively via UIA.{suffix}"

            self._click_fallback(cx, cy)
            self._guard.note_assistant_cursor(cx, cy)
            note = self._guard.after(snap)
            suffix = f" ({note})" if note else ""
            return f"Clicked #{number} '{item.name}' at ({cx}, {cy}).{suffix}"
        except HumanTakeoverError as e:
            return str(e)

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


_NUM_LOCK = threading.Lock()
_NUM_INSTANCE: Optional[NumberedControlsManager] = None


def get_numbered_manager() -> NumberedControlsManager:
    """Thread-safe singleton accessor wiring PyQt6 overlay if available."""
    global _NUM_INSTANCE
    with _NUM_LOCK:
        if _NUM_INSTANCE is None:
            show_cb = None
            hide_cb = None
            try:
                from ui_numbers import get_numbers_overlay
                ov = get_numbers_overlay()
                if ov is not None:
                    show_cb = ov.show_badges
                    hide_cb = ov.hide_badges
            except Exception:
                pass
            _NUM_INSTANCE = NumberedControlsManager(
                show_overlay=show_cb,
                hide_overlay=hide_cb,
            )
        return _NUM_INSTANCE
