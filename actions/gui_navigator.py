"""
actions/gui_navigator.py
Action tool for vision-guided desktop UI element navigation and clicking.

Architecture & Design Decisions:
- Follows SOLID principles:
  - Single Responsibility: Exposes high-level vision navigation actions to the assistant.
  - Dependency Inversion: Uses get_gui_grounding() singleton/dependency injection.
- Seamlessly auto-discovered by core/action_loader.py.
- Returns concise, descriptive feedback for speech and HUD logging.
"""

from __future__ import annotations

from typing import Any, Dict, Optional
import platform
import time

from core.gui_grounding import _trigger_ghost_highlight
from core.opensky_hands.guard import (
    HumanTakeoverError,
    TargetChangedError,
    get_safety_guard,
)
from core.opensky_hands.kill_switch import KillSwitchTriggeredError
from core.opensky_hands.preferences import get_speed_settings
from core.opensky_hands.resolver import ResolvedTarget, get_hybrid_resolver
from core.opensky_hands.uia_bridge import get_uia_bridge


def _actuate_click(
    x: int,
    y: int,
    click_type: str = "single",
    restore_cursor: Optional[tuple[int, int]] = None,
) -> str:
    import pyautogui

    try:
        from ui_pointer import get_virtual_pointer
        ptr = get_virtual_pointer()
        if ptr is not None:
            ptr.point_at(x, y, tap=True)
    except Exception:
        pass

    pyautogui.moveTo(x, y, duration=get_speed_settings().move_duration)
    time.sleep(get_speed_settings().settle_delay)
    ct = click_type.lower().strip()
    if ct in ("double", "double_click"):
        pyautogui.doubleClick(x, y)
        msg = f"double-clicked at ({x}, {y})"
    elif ct in ("right", "right_click"):
        pyautogui.rightClick(x, y)
        msg = f"right-clicked at ({x}, {y})"
    else:
        pyautogui.click(x, y)
        msg = f"clicked at ({x}, {y})"

    if restore_cursor is not None:
        try:
            pyautogui.moveTo(restore_cursor[0], restore_cursor[1], duration=0)
        except Exception:
            pass
    return msg


def _actuate_type(text: str, clear_first: bool = True, submit: bool = False) -> str:
    import pyautogui

    time.sleep(0.1)
    mod_key = "command" if platform.system() == "Darwin" else "ctrl"
    if clear_first:
        pyautogui.hotkey(mod_key, "a")
        time.sleep(0.05)
        pyautogui.press("backspace")
        time.sleep(0.05)

    try:
        import pyperclip

        pyperclip.copy(text)
        pyautogui.hotkey(mod_key, "v")
    except Exception:
        pyautogui.write(text, interval=0.02)

    time.sleep(0.1)
    if submit:
        pyautogui.press("enter")
        return f"typed '{text}' with Enter"
    return f"typed '{text}'"


def gui_navigator(
    parameters: Optional[Dict[str, Any]] = None,
    player: Any = None,
    speak: Any = None,
    resolver: Any = None,
    uia_bridge: Any = None,
    guard: Any = None,
    **kwargs
) -> str:
    """
    Handler for gui_navigator tool.
    Resolves elements local-first (Windows UIA -> Local OCR -> VLM fallback)
    and interacts with buttons, icons, menus, and input fields under SafetyGuard.
    """
    params = parameters or {}
    action = params.get("action", "click").strip().lower()
    description = params.get("description", "").strip()
    text = params.get("text", "")
    submit = bool(params.get("submit", False))
    clear_first = bool(params.get("clear_first", True))
    window = params.get("window", None)

    if not description:
        return "Please provide a description of the UI element to locate or click."

    valid_actions = (
        "click", "left_click", "double_click", "double",
        "right_click", "right", "type_in", "type", "input",
        "find", "locate", "inspect", "hover", "move_to", "copy", "read",
    )
    if action not in valid_actions:
        return f"Unknown action '{action}' for gui_navigator. Valid actions: click, double_click, right_click, type_in, find, hover, copy."

    if action in ("type_in", "type", "input") and not text:
        return f"Located element '{description}', but no text was provided to type."

    active_resolver = resolver or get_hybrid_resolver()
    active_uia = uia_bridge or get_uia_bridge()
    active_guard = guard or get_safety_guard()

    try:
        resolved: ResolvedTarget = active_resolver.resolve(description, window_query=window)
        res = resolved.grounding
        if not res.found:
            return res.summary()

        if action in ("find", "locate", "inspect"):
            return f"{res.summary()} [via {resolved.source}]"

        if action in ("click", "left_click", "double_click", "double", "right_click", "right"):
            if active_guard.is_duplicate_failed_click(action, res.x, res.y):
                return f"Blocked duplicate click at ({res.x}, {res.y}) — previous click produced no visible change."

        # Reset stale cursor baseline from earlier commands so normal mouse movement
        # between separate requests never triggers a false HumanTakeoverError.
        active_guard.reset()
        snap = active_guard.before(action, res.x, res.y)
        _trigger_ghost_highlight(res.x, res.y, res.label)

        if action in ("hover", "move_to"):
            import pyautogui
            pyautogui.moveTo(res.x, res.y, duration=0.25)
            active_guard.note_assistant_cursor(res.x, res.y)
            res.action_performed = f"hovered at ({res.x}, {res.y})"
            return f"{res.summary()} [via {resolved.source}]"

        if action in ("click", "left_click"):
            if (
                resolved.source == "uia"
                and resolved.uia_window
                and resolved.uia_control
                and resolved.uia_control.get("role") == "button"
                and active_uia.press(resolved.uia_window, resolved.uia_control)
            ):
                res.action_performed = f"invoked button natively via UIA at ({res.x}, {res.y})"
            else:
                res.action_performed = _actuate_click(
                    res.x, res.y, "single", restore_cursor=snap.cursor
                )
                active_guard.note_assistant_cursor(*snap.cursor)
            note = active_guard.after(snap)
            suffix = f" ({note})" if note else ""
            return f"{res.summary()} [via {resolved.source}]{suffix}"

        if action in ("double_click", "double"):
            res.action_performed = _actuate_click(
                res.x, res.y, "double", restore_cursor=snap.cursor
            )
            active_guard.note_assistant_cursor(*snap.cursor)
            note = active_guard.after(snap)
            suffix = f" ({note})" if note else ""
            return f"{res.summary()} [via {resolved.source}]{suffix}"

        if action in ("right_click", "right"):
            res.action_performed = _actuate_click(
                res.x, res.y, "right", restore_cursor=snap.cursor
            )
            active_guard.note_assistant_cursor(*snap.cursor)
            note = active_guard.after(snap)
            suffix = f" ({note})" if note else ""
            return f"{res.summary()} [via {resolved.source}]{suffix}"

        if action in ("type_in", "type", "input"):
            click_msg = _actuate_click(res.x, res.y, "single")
            active_guard.note_assistant_cursor(res.x, res.y)
            type_snap = active_guard.before("type")
            active_guard.verify_focus_before_type(type_snap)
            type_msg = _actuate_type(text, clear_first=clear_first, submit=submit)
            res.action_performed = f"{click_msg} and {type_msg}"
            return f"{res.summary()} [via {resolved.source}]"

        if action in ("copy", "read"):
            import pyautogui
            import pyperclip
            pyperclip.copy("")
            _actuate_click(res.x, res.y, "single")
            time.sleep(0.08)
            pyautogui.tripleClick(res.x, res.y)
            time.sleep(0.08)
            mod_key = "command" if platform.system() == "Darwin" else "ctrl"
            pyautogui.hotkey(mod_key, "c")
            time.sleep(0.15)
            copied = (pyperclip.paste() or "").strip()
            if not copied:
                return f"Failed to copy text from '{res.label}' — clipboard remained empty."
            return f"Copied from '{res.label}': {copied[:400]}"

    except (KillSwitchTriggeredError, HumanTakeoverError, TargetChangedError) as e:
        return str(e)
    except Exception as e:
        print(f"[gui_navigator] Error: {e}")
        return f"GUI navigation failed: {e}"


# ── Auto-Discovered Tool Declaration ──────────────────────────────────────────
TOOL = {
    "name": "gui_navigator",
    "description": (
        "Visually inspects the screen and clicks or types into UI elements (buttons, icons, "
        "tabs, input boxes, search bars, menus). Use this whenever asked to click on a button or icon on screen, "
        "or fill in a field that requires visual location."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "click | double_click | right_click | type_in | find | hover | copy",
            },
            "description": {
                "type": "STRING",
                "description": "Natural language description of the UI element (e.g. 'Run button', 'Search bar', 'Extensions icon', 'Close tab').",
            },
            "text": {
                "type": "STRING",
                "description": "Text to type if action is 'type_in'.",
            },
            "submit": {
                "type": "BOOLEAN",
                "description": "Whether to press Enter after typing (for 'type_in'). Default is false.",
            },
            "clear_first": {
                "type": "BOOLEAN",
                "description": "Whether to clear existing text before typing (for 'type_in'). Default is true.",
            },
            "window": {
                "type": "STRING",
                "description": "Optional window or application name to focus visual search on (e.g. 'VS Code', 'Chrome').",
            },
        },
        "required": ["description"],
    },
    "handler": gui_navigator,
}
