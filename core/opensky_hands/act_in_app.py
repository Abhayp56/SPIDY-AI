"""
core/opensky_hands/act_in_app.py — ASTRA-Style Batched Desktop Execution Engine.

Adapted from ASTRA's `read_window` and `act_in_app` (`showcase/tauri/sidecar/tools.mjs`):
  - `read_window()`: returns the active foreground window title and numbered UIA
    controls in <150ms without taking a screenshot.
  - `act_in_app(steps, target)`: executes 1-25 sequential steps in ONE tool call
    (`click_text`, `fill`, `click`, `type`, `key`, `scroll`, `wait`, `open`, `copy`,
    `click_at`), verifies `ValuePattern` text readback on `fill`, intercepts
    address-bar URL typing into instant `open`, enforces `SafetyGuard` + `LoopGuard`
    + `KillSwitch`, and returns `"Now showing: <window>\n<updated controls>"` so
    S.P.I.D.Y. always sees the post-action UI state immediately.
"""
from __future__ import annotations

import os
import platform
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.opensky_hands.guard import HumanTakeoverError, SafetyGuard, TargetChangedError, get_safety_guard
from core.opensky_hands.kill_switch import KillSwitchTriggeredError
from core.opensky_hands.loop_guard import LoopGuard, get_loop_guard
from core.opensky_hands.preferences import SpeedSettings, get_speed_settings
from core.opensky_hands.privacy import ControlItem, ScreenBounds, scrub_untrusted_text
from core.opensky_hands.resolver import HybridTargetResolver, ResolvedTarget, get_hybrid_resolver
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge

_KEY_ALIASES: Dict[str, str] = {
    "control": "ctrl",
    "ctl": "ctrl",
    "command": "ctrl",
    "cmd": "ctrl",
    "return": "enter",
    "esc": "escape",
    "del": "delete",
    "win": "winleft",
    "spacebar": "space",
}


def _default_foreground_title() -> str:
    if platform.system() != "Windows":
        return ""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return scrub_untrusted_text(buf.value or "")
    except Exception:
        return ""


def _format_control_list(items: List[ControlItem], limit: int = 40) -> str:
    if not items:
        return "(no UIA controls exposed — use screen_process or click_text)"
    lines = []
    for idx, c in enumerate(items[:limit], start=1):
        lines.append(f"{idx}. [{c.role}] {c.name}")
    if len(items) > limit:
        lines.append(f"... (+{len(items) - limit} more)")
    return "\n".join(lines)


class DesktopBatchEngine:
    """ASTRA-style `read_window` + batched `act_in_app` execution engine."""

    def __init__(
        self,
        uia_bridge: Optional[UIABridge] = None,
        resolver: Optional[HybridTargetResolver] = None,
        guard: Optional[SafetyGuard] = None,
        loop_guard: Optional[LoopGuard] = None,
        speed_provider: Optional[Callable[[], SpeedSettings]] = None,
        fg_title_fn: Optional[Callable[[], str]] = None,
    ):
        self._uia = uia_bridge or get_uia_bridge()
        self._resolver = resolver or get_hybrid_resolver()
        self._guard = guard or get_safety_guard()
        self._loop = loop_guard or get_loop_guard()
        self._speed = speed_provider or get_speed_settings
        self._fg_title = fg_title_fn or _default_foreground_title
        self._lock = threading.Lock()
        self._last_window: Optional[str] = None
        self._last_controls: List[ControlItem] = []

    def read_window(self, target: str = "front") -> str:
        """Read the active foreground window's title and numbered UIA controls."""
        title = self._fg_title() or target
        bounds = self._uia._bounds_provider()  # noqa: SLF001
        win_token, items = self._uia.snapshot(bounds=bounds)
        with self._lock:
            self._last_window = win_token
            self._last_controls = list(items)
        return f"Window: {title}\nControls:\n{_format_control_list(items)}"

    def act_in_app(self, steps: List[Dict[str, Any]], target: str = "front") -> str:
        """
        Execute 1-25 sequential steps in one batched call, returning the updated
        window state and controls.
        """
        if not isinstance(steps, list) or not steps:
            return "Provide at least one step in 'steps'."
        if len(steps) > 25:
            return "Too many steps in one batch (max 25)."

        args_snapshot = {"target": target, "steps": steps}
        refusal = self._loop.check_before("act_in_app", args_snapshot)
        if refusal:
            return refusal

        self._guard.reset()
        speed = self._speed()
        done_log: List[str] = []
        unconfirmed = False
        copied_texts: List[str] = []

        try:
            bounds = self._uia._bounds_provider()  # noqa: SLF001
            with self._lock:
                locked_window = self._last_window
                cached_controls = list(self._last_controls)

            for raw_step in steps:
                if not isinstance(raw_step, dict):
                    continue
                do = str(raw_step.get("do", "")).strip().lower()
                if do in ("read_window", "take_screenshot", "screenshot"):
                    continue

                self._guard.check_takeover()

                if do == "wait":
                    secs = max(0.1, min(15.0, float(raw_step.get("seconds", 1.0))))
                    self._sleep_interruptible(secs)
                    done_log.append(f"waited {secs:.1f}s")
                    continue

                if do == "open":
                    url_or_app = str(raw_step.get("text") or raw_step.get("target") or "").strip()
                    msg = self._exec_open(url_or_app)
                    done_log.append(msg)
                    locked_window = None  # Foreground app intentionally changed
                    continue

                if do == "scroll":
                    direction = str(raw_step.get("direction", "down")).lower()
                    amount = max(50, min(3000, int(raw_step.get("amount", 500))))
                    dy = amount if direction == "up" else -amount
                    self._exec_scroll(dy)
                    done_log.append(f"scrolled {direction} {amount}")
                    continue

                if do == "key":
                    key_str = str(raw_step.get("key") or raw_step.get("text") or "").strip()
                    if key_str:
                        self._exec_key(key_str)
                        done_log.append(f"pressed {key_str}")
                    continue

                if do == "type":
                    txt = str(raw_step.get("text") or "")
                    snap = self._guard.before("type")
                    self._guard.verify_focus_before_type(snap)
                    self._exec_paste(txt, submit=bool(raw_step.get("submit", False)))
                    done_log.append(f"typed {len(txt)} chars")
                    continue

                if do == "fill":
                    field = str(raw_step.get("field") or raw_step.get("target") or "").strip()
                    txt = str(raw_step.get("text") or "")
                    submit = bool(raw_step.get("submit", False))
                    if not field:
                        raise RuntimeError("fill step requires 'field'.")
                    msg, confirmed = self._exec_fill(field, txt, submit, bounds, speed)
                    if not confirmed:
                        unconfirmed = True
                    done_log.append(msg)
                    continue

                if do == "click_text":
                    label = str(raw_step.get("text") or raw_step.get("target") or "").strip()
                    if not label:
                        raise RuntimeError("click_text step requires 'text'.")
                    msg = self._exec_click_label(label, locked_window, bounds, speed)
                    done_log.append(msg)
                    continue

                if do == "click":
                    cid = raw_step.get("id")
                    if cid is None:
                        label = str(raw_step.get("text") or raw_step.get("target") or "").strip()
                        if not label:
                            raise RuntimeError("click step requires 'id' or 'text'.")
                        msg = self._exec_click_label(label, locked_window, bounds, speed)
                    else:
                        idx = int(cid)
                        if idx < 1 or idx > len(cached_controls):
                            raise RuntimeError(f"No control #{idx} in last read_window (1-{len(cached_controls)}).")
                        ctrl_item = cached_controls[idx - 1]
                        msg = self._exec_click_control(ctrl_item, locked_window, bounds, speed)
                    done_log.append(msg)
                    continue

                if do == "click_at":
                    nx = int(raw_step.get("x", 0))
                    ny = int(raw_step.get("y", 0))
                    px = int(bounds.x + (nx * bounds.width) / 1000.0)
                    py = int(bounds.y + (ny * bounds.height) / 1000.0)
                    if not self._guard.verify_window_before_click(locked_window):
                        raise RuntimeError("Popup or window change interrupted click_at.")
                    self._exec_mouse_click(px, py, speed)
                    done_log.append(f"clicked at ({px}, {py})")
                    continue

                if do == "copy":
                    target_desc = str(raw_step.get("text") or raw_step.get("target") or "").strip()
                    copied = self._exec_copy(target_desc)
                    copied_texts.append(copied)
                    done_log.append(f"copied {len(copied)} chars")
                    continue

                raise RuntimeError(f"Unsupported step action '{do}'.")

            # Re-read updated foreground window controls after the batch!
            time.sleep(0.1)
            new_title = self._fg_title() or target
            new_win, new_items = self._uia.snapshot(bounds=bounds)
            with self._lock:
                self._last_window = new_win
                self._last_controls = list(new_items)

            note = (
                "\nNot confirmed: typed text could not be read back via UIA; verify with screen_process before assuming it landed."
                if unconfirmed
                else ""
            )
            copied_block = (
                "\nCopied text:\n" + "\n---\n".join(copied_texts)
                if copied_texts
                else ""
            )
            out = (
                f"Executed: {', '.join(done_log) or 'nothing'}.{note}{copied_block}\n"
                f"Now showing: {new_title}\n{_format_control_list(new_items)}"
            )
            self._loop.record_after("act_in_app", args_snapshot, out, failed=False)
            return out

        except (KillSwitchTriggeredError, HumanTakeoverError, TargetChangedError) as e:
            msg = str(e)
            self._loop.record_after("act_in_app", args_snapshot, msg, failed=True)
            return msg
        except Exception as e:
            msg = f"act_in_app stopped: {e}"
            self._loop.record_after("act_in_app", args_snapshot, msg, failed=True)
            return msg

    def _sleep_interruptible(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._guard.check_takeover()
            time.sleep(min(0.2, max(0.01, end - time.monotonic())))

    def _exec_fill(
        self,
        field: str,
        text: str,
        submit: bool,
        bounds: ScreenBounds,
        speed: SpeedSettings,
    ) -> Tuple[str, bool]:
        # 1. Try native Windows UIA ValuePattern.SetValue() + readback
        res = self._uia.fill_control(field, text)
        if res.get("status") == "value_pattern" and res.get("confirmed"):
            if submit:
                self._exec_key("enter")
            return f"filled '{field}' via UIA (confirmed)", True

        # 2. Fallback: locate via HybridTargetResolver, click, clear, paste, verify
        resolved: ResolvedTarget = self._resolver.resolve(field)
        if not resolved.grounding.found:
            raise RuntimeError(f"No text field found matching '{field}'.")
        px, py = resolved.grounding.x, resolved.grounding.y
        self._exec_mouse_click(px, py, speed, restore=False)
        snap = self._guard.before("type")
        self._guard.verify_focus_before_type(snap)
        self._exec_paste(text, clear_first=True, submit=submit)
        return f"filled '{field}' via paste", bool(res.get("confirmed"))

    def _exec_click_label(
        self,
        label: str,
        locked_window: Optional[str],
        bounds: ScreenBounds,
        speed: SpeedSettings,
    ) -> str:
        resolved: ResolvedTarget = self._resolver.resolve(label)
        if not resolved.grounding.found:
            raise RuntimeError(f"No visible control found matching '{label}'.")
        if (
            resolved.source == "uia"
            and resolved.uia_window
            and resolved.uia_control
            and resolved.uia_control.get("role") == "button"
            and self._uia.press(resolved.uia_window, resolved.uia_control)
        ):
            return f"clicked '{resolved.grounding.label}' via UIA"
        if not self._guard.verify_window_before_click(locked_window):
            raise RuntimeError("Popup or window change interrupted click.")
        self._exec_mouse_click(resolved.grounding.x, resolved.grounding.y, speed)
        return f"clicked '{resolved.grounding.label}'"

    def _exec_click_control(
        self,
        item: ControlItem,
        locked_window: Optional[str],
        bounds: ScreenBounds,
        speed: SpeedSettings,
    ) -> str:
        win = item.target.get("window")
        ctrl = item.target.get("control")
        if win and ctrl and ctrl.get("role") == "button" and self._uia.press(win, ctrl):
            return f"clicked '{item.name}' via UIA"
        if not self._guard.verify_window_before_click(locked_window):
            raise RuntimeError("Popup or window change interrupted click.")
        px = int(bounds.x + (item.x * bounds.width) / 1000.0)
        py = int(bounds.y + (item.y * bounds.height) / 1000.0)
        self._exec_mouse_click(px, py, speed)
        return f"clicked '{item.name}'"

    def _exec_copy(self, target_desc: str) -> str:
        import pyautogui
        import pyperclip

        pyperclip.copy("")
        if target_desc:
            resolved: ResolvedTarget = self._resolver.resolve(target_desc)
            if not resolved.grounding.found:
                raise RuntimeError(f"Could not locate '{target_desc}' to copy.")
            pyautogui.click(resolved.grounding.x, resolved.grounding.y)
            time.sleep(0.06)
            pyautogui.tripleClick(resolved.grounding.x, resolved.grounding.y)
            time.sleep(0.06)
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.15)
        copied = (pyperclip.paste() or "").strip()
        if not copied:
            raise RuntimeError("Copy failed: clipboard remained empty.")
        return copied

    @staticmethod
    def _exec_open(target: str) -> str:
        if re.match(r"^https?://", target, re.IGNORECASE) or "." in target and " " not in target:
            url = target if "://" in target else f"https://{target}"
            if platform.system() == "Windows":
                os.startfile(url)  # type: ignore[attr-defined]
            return f"opened {url}"
        from core.opensky_hands.local_router import open_local_target
        return open_local_target(target)

    @staticmethod
    def _exec_scroll(dy: int) -> None:
        import pyautogui
        pyautogui.scroll(dy)

    @staticmethod
    def _exec_key(key_str: str) -> None:
        import pyautogui
        keys = [_KEY_ALIASES.get(k.strip().lower(), k.strip().lower()) for k in key_str.split("+") if k.strip()]
        if len(keys) == 1:
            pyautogui.press(keys[0])
        elif keys:
            pyautogui.hotkey(*keys)

    @staticmethod
    def _exec_paste(text: str, clear_first: bool = False, submit: bool = False) -> None:
        import pyautogui
        import pyperclip

        if clear_first:
            pyautogui.hotkey("ctrl", "a")
            time.sleep(0.04)
            pyautogui.press("backspace")
            time.sleep(0.04)
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        if submit:
            time.sleep(0.05)
            pyautogui.press("enter")

    @staticmethod
    def _exec_mouse_click(x: int, y: int, speed: SpeedSettings, restore: bool = True) -> None:
        import pyautogui

        orig = pyautogui.position() if restore else None
        try:
            from ui_pointer import get_virtual_pointer
            ptr = get_virtual_pointer()
            if ptr is not None:
                ptr.point_at(x, y, tap=True)
        except Exception:
            pass
        pyautogui.moveTo(x, y, duration=speed.move_duration)
        time.sleep(speed.settle_delay)
        pyautogui.click(x, y)
        if orig is not None:
            pyautogui.moveTo(orig.x, orig.y, duration=0)


_BATCH_LOCK = threading.Lock()
_BATCH_INSTANCE: Optional[DesktopBatchEngine] = None


def get_batch_engine() -> DesktopBatchEngine:
    """Thread-safe singleton accessor for DesktopBatchEngine."""
    global _BATCH_INSTANCE
    with _BATCH_LOCK:
        if _BATCH_INSTANCE is None:
            _BATCH_INSTANCE = DesktopBatchEngine()
        return _BATCH_INSTANCE
