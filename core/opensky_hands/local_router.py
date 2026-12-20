"""
core/opensky_hands/local_router.py — 4-Tier Local-First Command Router.

Adapted from Opensky's `run()` and `app/commands.js`:
  Routes deterministic desktop commands locally in <50ms before touching
  Gemini Live or cloud LLMs:
    1. Tier 1: Set-of-Mark numbered commands ("show numbers", "click 2")
    2. Tier 2: Instant local shortcuts:
       - Browser tabs & navigation (new tab, next tab, switch to tab 3, go back, zoom in, ...)
       - Smart scroll + relative follow-ups ("scroll down 400", "a little more", multi-language)
       - Text editing & formatting ("select all", "copy selection", "bold the selection", "type ...")
       - App & folder launching (Chrome, Edge, VS Code, Word, Excel, Calculator, Downloads, ...)
       - Screen annotations, copy_region, and screen recording ("label Hello", "record screen")
    3. Tier 3: Saved deterministic workflows ("list workflows", "run workflow ...")
    4. Tier 4: Local-only pointing ("point to <target>" via UIA/OCR, no VLM fallback)
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from core.opensky_hands.numbers import (
    NumberedControlsManager,
    get_numbered_manager,
    parse_number_command,
)
from core.opensky_hands.resolver import HybridTargetResolver, get_hybrid_resolver
from core.opensky_hands.workflows import WorkflowStore

_FOLDERS: Dict[str, Path] = {
    "desktop": Path.home() / "Desktop",
    "downloads": Path.home() / "Downloads",
    "documents": Path.home() / "Documents",
    "pictures": Path.home() / "Pictures",
    "videos": Path.home() / "Videos",
}

_SAFE_APPS: Dict[str, str] = {
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "notes": "notepad.exe",
    "files": "explorer.exe",
    "file explorer": "explorer.exe",
    "settings": "ms-settings:",
    "browser": "https://www.google.com",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "word": "winword.exe",
    "microsoft word": "winword.exe",
    "excel": "excel.exe",
    "microsoft excel": "excel.exe",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "calendar": "outlookcal:",
    "mail": "mailto:",
    "whatsapp": "whatsapp:",
    "teams": "msteams:",
}

# Exact deterministic keyboard shortcuts (Windows/Linux conventions)
_SHORTCUT_PHRASES: Dict[str, Tuple[str, str]] = {
    # Browser
    "new tab": ("ctrl+t", "Opened a new tab."),
    "open a new tab": ("ctrl+t", "Opened a new tab."),
    "reopen closed tab": ("ctrl+shift+t", "Reopened the closed tab."),
    "next tab": ("ctrl+tab", "Switched to next tab."),
    "go to the next tab": ("ctrl+tab", "Switched to next tab."),
    "previous tab": ("ctrl+shift+tab", "Switched to previous tab."),
    "last tab": ("ctrl+9", "Switched to last tab."),
    "go back": ("alt+left", "Went back."),
    "go forward": ("alt+right", "Went forward."),
    "address bar": ("ctrl+l", "Focused the address bar."),
    "find on page": ("ctrl+f", "Opened find on page."),
    "zoom in": ("ctrl+=", "Zoomed in."),
    "zoom out": ("ctrl+-", "Zoomed out."),
    "reset zoom": ("ctrl+0", "Reset zoom."),
    "switch apps": ("alt+tab", "Switched apps."),
    # Page & caret navigation
    "page up": ("pageup", "Paged up."),
    "page down": ("pagedown", "Paged down."),
    "scroll to the top": ("ctrl+home", "Scrolled to the top."),
    "scroll to the bottom": ("ctrl+end", "Scrolled to the bottom."),
    "start of line": ("home", "Moved to start of line."),
    "end of line": ("end", "Moved to end of line."),
    # Text selection & formatting
    "select previous word": ("ctrl+shift+left", "Selected previous word."),
    "select next word": ("ctrl+shift+right", "Selected next word."),
    "select to the start of the line": ("shift+home", "Selected to start of line."),
    "select to the end of the line": ("shift+end", "Selected to end of line."),
    "select all": ("ctrl+a", "Selected all."),
    "copy selection": ("ctrl+c", "Copied selection."),
    "bold the selection": ("ctrl+b", "Toggled bold."),
    "italicize the selection": ("ctrl+i", "Toggled italic."),
    "underline the selection": ("ctrl+u", "Toggled underline."),
}

# Multi-language local scroll phrases (dir: +1 up, -1 down)
_I18N_SCROLL: Dict[str, int] = {
    "desplázate hacia abajo": -1,
    "desplazate hacia abajo": -1,
    "desplázate hacia arriba": 1,
    "desplazate hacia arriba": 1,
    "مرر للأسفل": -1,
    "مرر للأعلى": 1,
    "向下滚动": -1,
    "向上滚动": 1,
    "sogeza chini": -1,
    "sogeza juu": 1,
    "नीचे स्क्रॉल करें": -1,
    "ऊपर स्क्रॉल करें": 1,
}

_I18N_SCROLL_MORE = frozenset({"a little more", "a bit more", "再滚动一点", "再滾動一點", "再捲動一點"})

_POLITE_PREFIX_RE = re.compile(
    r"^(?:hey\s+spidy\s*,?\s*)?(?:can\s+you\s+|could\s+you\s+)?(?:please\s+)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LocalRouteResult:
    """Outcome of attempting to route a command locally."""
    handled: bool
    tier: str = "none"  # "numbers" | "shortcut" | "workflow" | "point" | "screen" | "none"
    message: str = ""


def open_local_target(name: str) -> str:
    """Open a known user folder or standard OS utility locally (respecting preferred_apps)."""
    from core.opensky_hands.preferences import resolve_preferred_app

    key = (name or "").strip().lower()
    key = re.sub(r"^my\s+", "", key)
    key = re.sub(r"\s+(?:folder|app)$", "", key).strip()
    if key in ("browser", "editor", "mail", "chat"):
        key = resolve_preferred_app(key)
    if key in _FOLDERS:
        target = _FOLDERS[key]
        target.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return f"Opened {key}."
    if key in _SAFE_APPS:
        cmd = _SAFE_APPS[key]
        if platform.system() == "Windows":
            try:
                os.startfile(cmd)  # type: ignore[attr-defined]
            except OSError:
                subprocess.Popen(cmd, shell=True)
        else:
            subprocess.Popen([cmd])
        return f"Opened {key}."
    raise ValueError(f"Unknown local target '{name}'.")


class LocalRouter:
    """
    4-tier local-first command router. Returns `LocalRouteResult(handled=False)`
    for any natural-language or complex request so S.P.I.D.Y.'s AI brain handles it.
    """

    def __init__(
        self,
        numbered_manager: Optional[NumberedControlsManager] = None,
        workflow_store: Optional[WorkflowStore] = None,
        resolver: Optional[HybridTargetResolver] = None,
        open_fn: Optional[Callable[[str], str]] = None,
        scroll_fn: Optional[Callable[[int], None]] = None,
        press_fn: Optional[Callable[[str], None]] = None,
        type_fn: Optional[Callable[[str], None]] = None,
        pointer_fn: Optional[Callable[[int, int], None]] = None,
        label_fn: Optional[Callable[[str], str]] = None,
        copy_region_fn: Optional[Callable[[], str]] = None,
        record_fn: Optional[Callable[[int], str]] = None,
    ):
        self._numbers = numbered_manager or get_numbered_manager()
        self._workflows = workflow_store or WorkflowStore()
        self._resolver = resolver or get_hybrid_resolver()
        self._open_fn = open_fn or open_local_target
        self._scroll_fn = scroll_fn or self._default_scroll
        self._press_fn = press_fn or self._default_press
        self._type_fn = type_fn or self._default_type
        self._pointer_fn = pointer_fn or self._default_pointer
        self._label_fn = label_fn or self._default_label
        self._copy_region_fn = copy_region_fn or self._default_copy_region
        self._record_fn = record_fn or self._default_record
        self._last_scroll_dir: int = 0
        self._last_scroll_at: float = 0.0

    @staticmethod
    def _default_scroll(dy: int) -> None:
        import pyautogui
        pyautogui.scroll(dy)

    @staticmethod
    def _default_press(shortcut: str) -> None:
        import pyautogui
        keys = [k.strip() for k in shortcut.split("+") if k.strip()]
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)

    @staticmethod
    def _default_type(text: str) -> None:
        import pyautogui
        import pyperclip
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")

    @staticmethod
    def _default_pointer(x: int, y: int) -> None:
        try:
            from ui_pointer import get_virtual_pointer
            ptr = get_virtual_pointer()
            if ptr is not None:
                ptr.point_at(x, y, tap=False)
        except Exception:
            pass

    @staticmethod
    def _default_label(text: str) -> str:
        from core.opensky_hands.screen_tools import show_screen_label
        return show_screen_label(text)

    @staticmethod
    def _default_copy_region() -> str:
        from core.opensky_hands.screen_tools import copy_screen_region_to_clipboard
        return copy_screen_region_to_clipboard()

    @staticmethod
    def _default_record(seconds: int) -> str:
        from core.opensky_hands.screen_tools import record_screen_clip
        return record_screen_clip(seconds=seconds)

    def _strip_polite(self, text: str) -> str:
        stripped = _POLITE_PREFIX_RE.sub("", text.strip(), count=1).strip()
        return stripped or text.strip()

    def try_handle(self, text: str) -> LocalRouteResult:
        """Attempt to handle `text` locally via Tiers 1-4."""
        if not isinstance(text, str) or not text.strip():
            return LocalRouteResult(handled=False)

        raw = self._strip_polite(text)
        low = re.sub(r"\s+", " ", raw.lower()).rstrip(".!?")

        # Tier 1: Set-of-Mark numbered commands
        num_cmd = parse_number_command(raw, active=self._numbers.active)
        if num_cmd is not None:
            if num_cmd == "show":
                return LocalRouteResult(True, "numbers", self._numbers.show())
            if num_cmd == "hide":
                return LocalRouteResult(True, "numbers", self._numbers.clear())
            if num_cmd == 0:
                return LocalRouteResult(True, "numbers", "Say a number between 1 and 48.")
            return LocalRouteResult(True, "numbers", self._numbers.click(int(num_cmd)))

        # Tier 2A: Exact browser, navigation & text shortcuts
        if low in _SHORTCUT_PHRASES:
            sc, msg = _SHORTCUT_PHRASES[low]
            self._press_fn(sc)
            return LocalRouteResult(True, "shortcut", msg)

        m_tab = re.match(r"^switch to tab ([1-8])$", low)
        if m_tab:
            n = m_tab.group(1)
            self._press_fn(f"ctrl+{n}")
            return LocalRouteResult(True, "shortcut", f"Switched to tab {n}.")

        m_arrow = re.match(r"^press (?:the )?(left|right|up|down) arrow(?: key)?$", low)
        if m_arrow:
            arrow = m_arrow.group(1)
            self._press_fn(arrow)
            return LocalRouteResult(True, "shortcut", f"Pressed {arrow} arrow.")

        # Tier 2B: Smart scroll, parameterized scroll, relative follow-ups & i18n
        if low in _I18N_SCROLL_MORE:
            if self._last_scroll_dir and (time.monotonic() - self._last_scroll_at) <= 15.0:
                dy = 200 * self._last_scroll_dir
                self._scroll_fn(dy)
                self._last_scroll_at = time.monotonic()
                return LocalRouteResult(True, "shortcut", f"Scrolled {'up' if dy > 0 else 'down'} a little more.")
            return LocalRouteResult(True, "shortcut", "Scroll up or down first.")

        if low in _I18N_SCROLL:
            direction = _I18N_SCROLL[low]
            self._scroll_fn(600 * direction)
            self._last_scroll_dir = direction
            self._last_scroll_at = time.monotonic()
            return LocalRouteResult(True, "shortcut", f"Scrolled {'up' if direction > 0 else 'down'}.")

        m_scroll = re.match(r"^scroll\s+(up|down)(?:\s+(\d{1,4}|a\s+little|a\s+bit))?$", low)
        if m_scroll:
            direction = 1 if m_scroll.group(1) == "up" else -1
            arg = m_scroll.group(2)
            if not arg:
                amount = 600
            elif arg.startswith("a "):
                amount = 200
            else:
                amount = max(1, min(3000, int(arg)))
            self._scroll_fn(amount * direction)
            self._last_scroll_dir = direction
            self._last_scroll_at = time.monotonic()
            return LocalRouteResult(True, "shortcut", f"Scrolled {'up' if direction > 0 else 'down'} {amount}.")

        # Tier 2C: Type literal text, press shortcut, open app/folder
        m_type = re.match(r"^type\s+(.+)$", raw, re.IGNORECASE)
        if m_type:
            literal = m_type.group(1)
            self._type_fn(literal)
            return LocalRouteResult(True, "shortcut", f"Typed {len(literal)} character(s).")

        m_open = re.match(r"^open(?:\s+up)?\s+(.+)$", low)
        if m_open:
            raw_target = re.sub(r"^my\s+", "", m_open.group(1).strip())
            clean_target = re.sub(r"\s+(?:folder|app)$", "", raw_target).strip()
            if clean_target in _FOLDERS or clean_target in _SAFE_APPS:
                return LocalRouteResult(True, "shortcut", self._open_fn(clean_target))

        m_press = re.match(r"^press\s+([a-z0-9+\-_.,/=\[\]]+)$", low)
        if m_press:
            shortcut = m_press.group(1).strip().replace("primary+", "ctrl+")
            self._press_fn(shortcut)
            return LocalRouteResult(True, "shortcut", f"Pressed {shortcut}.")

        # Tier 2D: Screen labels, copy_region, and screen recording
        m_label = re.match(r"^label\s+(.+)$", raw, re.IGNORECASE)
        if m_label:
            return LocalRouteResult(True, "screen", self._label_fn(m_label.group(1).strip()))

        if low in ("copy region", "copy screen", "screenshot to clipboard"):
            return LocalRouteResult(True, "screen", self._copy_region_fn())

        m_rec = re.match(r"^record(?:\s+screen)?(?:\s+for\s+(\d{1,2})\s*(?:s|sec|secs|seconds)?)?$", low)
        if m_rec:
            secs = int(m_rec.group(1)) if m_rec.group(1) else 5
            secs = max(1, min(30, secs))
            return LocalRouteResult(True, "screen", self._record_fn(secs))

        # Tier 3: Deterministic saved workflows
        if low == "list workflows":
            names = self._workflows.list_names()
            msg = ("Saved workflows: " + ", ".join(names)) if names else "No saved workflows yet."
            return LocalRouteResult(True, "workflow", msg)

        m_del_wf = re.match(r"^delete\s+workflow\s+(.+)$", raw, re.IGNORECASE)
        if m_del_wf:
            return LocalRouteResult(True, "workflow", self._workflows.delete(m_del_wf.group(1).strip()))

        m_save_wf = re.match(r"^save\s+workflow\s+([^:]+):\s*(.+)$", raw, re.IGNORECASE)
        if m_save_wf:
            wf_name = m_save_wf.group(1).strip()
            steps = [s.strip() for s in m_save_wf.group(2).split(";") if s.strip()]
            try:
                return LocalRouteResult(True, "workflow", self._workflows.save(wf_name, steps))
            except ValueError as e:
                return LocalRouteResult(True, "workflow", str(e))

        m_run_wf = re.match(r"^run\s+workflow\s+(.+?)(?:\s+with\s+(.+))?$", raw, re.IGNORECASE)
        if m_run_wf:
            wf_name = m_run_wf.group(1).strip()
            wf_input = m_run_wf.group(2).strip() if m_run_wf.group(2) else None
            try:
                return LocalRouteResult(True, "workflow", self._workflows.run(wf_name, wf_input))
            except ValueError as e:
                return LocalRouteResult(True, "workflow", str(e))

        # Tier 4: Local-only pointing & Guide Mode (UIA -> Local OCR, NO VLM call)
        m_guide = re.match(
            r"^(?:guide\s+me\s+to|show\s+me\s+where)\s+(?:the\s+)?(.+?)(?:\s+is)?$",
            raw,
            re.IGNORECASE,
        )
        if m_guide:
            target_desc = m_guide.group(1).strip().rstrip(".!?")
            if len(target_desc) <= 96:
                resolved = self._resolver.resolve(target_desc, allow_vlm_fallback=False)
                if resolved.grounding.found:
                    from core.opensky_hands.screen_tools import show_screen_box
                    g = resolved.grounding
                    self._pointer_fn(g.x, g.y)
                    if len(g.box_2d) == 4:
                        ymin, xmin, ymax, xmax = g.box_2d
                        show_screen_box(xmin, ymin, max(20, xmax - xmin), max(20, ymax - ymin), text=g.label)
                    return LocalRouteResult(
                        True,
                        "point",
                        f"Highlighted '{g.label}' at ({g.x}, {g.y}) [via {resolved.source}].",
                    )

        m_point = re.match(r"^(?:point\s+(?:to|at)|highlight)\s+(?:the\s+)?(.+)$", raw, re.IGNORECASE)
        if m_point:
            target_desc = m_point.group(1).strip().rstrip(".!?")
            if len(target_desc) <= 96:
                resolved = self._resolver.resolve(target_desc, allow_vlm_fallback=False)
                if resolved.grounding.found:
                    self._pointer_fn(resolved.grounding.x, resolved.grounding.y)
                    return LocalRouteResult(
                        True,
                        "point",
                        f"Pointed to '{resolved.grounding.label}' at ({resolved.grounding.x}, {resolved.grounding.y}) [via {resolved.source}].",
                    )

        return LocalRouteResult(handled=False)


_ROUTER_LOCK = threading.Lock()
_ROUTER_INSTANCE: Optional[LocalRouter] = None


def get_local_router() -> LocalRouter:
    """Thread-safe singleton accessor for LocalRouter."""
    global _ROUTER_INSTANCE
    with _ROUTER_LOCK:
        if _ROUTER_INSTANCE is None:
            _ROUTER_INSTANCE = LocalRouter()
        return _ROUTER_INSTANCE
