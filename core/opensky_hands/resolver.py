"""
core/opensky_hands/resolver.py — Local-First Hybrid Target Resolver.

Architecture & Design Decisions:
- Resolves UI targets using a 3-tier waterfall before incurring cloud VLM latency:
    1. Windows UIA Control Tree (`UIABridge.snapshot()` + `find_label()`)
    2. Local On-Device OCR (`LocalOCREngine` + `match_ocr_label()`)
    3. Cloud VLM Fallback (`GuiGroundingEngine.find_element()`)
- Preserves full backward compatibility with `core.gui_grounding.GroundingResult`
  and `actions/gui_navigator.py`.
- Uses Dependency Injection for all collaborators so every tier can be tested
  independently.
"""
from __future__ import annotations

import ctypes
import logging
import platform
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Tuple

from core.gui_grounding import GroundingResult, GuiGroundingEngine, get_gui_grounding
from core.opensky_hands.ocr import LocalOCREngine, match_ocr_label
from core.opensky_hands.privacy import ScreenBounds, find_label
from core.opensky_hands.uia_bridge import UIABridge, get_uia_bridge

logger = logging.getLogger("OpenskyHybridResolver")


@dataclass
class ResolvedTarget:
    """Extended resolution result tracking which tier resolved the target."""
    grounding: GroundingResult
    source: str = "none"  # "uia" | "local_ocr" | "vlm" | "none"
    uia_window: Optional[str] = None
    uia_control: Optional[Dict[str, Any]] = field(default=None, repr=False)


def _default_screen_capture() -> Tuple[bytes, int, int, int, int]:
    """Capture primary monitor PNG bytes and return (png_bytes, left, top, width, height)."""
    import mss
    import mss.tools

    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        shot = sct.grab(mon)
        png_bytes = mss.tools.to_png(shot.rgb, shot.size)
        return (
            png_bytes,
            int(mon["left"]),
            int(mon["top"]),
            int(mon["width"]),
            int(mon["height"]),
        )


def _default_foreground_title() -> str:
    """Return active foreground window title on Windows, or ''."""
    if platform.system() != "Windows":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or ""
    except Exception:
        return ""


class HybridTargetResolver:
    """
    Resolves a natural-language UI element description locally first (UIA -> OCR),
    falling back to GuiGroundingEngine (Gemini VLM) only when local tiers miss.
    """

    def __init__(
        self,
        uia_bridge: Optional[UIABridge] = None,
        ocr_engine: Optional[LocalOCREngine] = None,
        vlm_grounding: Optional[GuiGroundingEngine] = None,
        screen_capturer: Optional[Callable[[], Tuple[bytes, int, int, int, int]]] = None,
        foreground_title_fn: Optional[Callable[[], str]] = None,
    ):
        self._uia = uia_bridge or get_uia_bridge()
        self._ocr = ocr_engine or LocalOCREngine()
        self._vlm = vlm_grounding or get_gui_grounding()
        self._capture = screen_capturer or _default_screen_capture
        self._fg_title = foreground_title_fn or _default_foreground_title

    def _foreground_matches(self, window_query: Optional[str]) -> bool:
        if not window_query:
            return True
        title = self._fg_title().lower()
        return bool(title and window_query.strip().lower() in title)

    def resolve(
        self,
        description: str,
        window_query: Optional[str] = None,
        allow_vlm_fallback: bool = True,
    ) -> ResolvedTarget:
        """
        Resolve `description` to screen coordinates.

        Uses UIA -> Local OCR whenever no `window_query` is given OR `window_query`
        already matches the foreground window; otherwise uses VLM WindowTracker crop.
        """
        desc = (description or "").strip()
        if not desc:
            return ResolvedTarget(
                grounding=GroundingResult(found=False, label="", error="Empty description"),
                source="none",
            )

        # Tier 1 & 2: Foreground Windows UIA Control Tree -> Local OCR
        if self._foreground_matches(window_query):
            uia_hit = self._try_uia(desc)
            if uia_hit is not None:
                return uia_hit

            ocr_hit = self._try_local_ocr(desc)
            if ocr_hit is not None:
                return ocr_hit

        # Tier 3: Cloud VLM Fallback
        if allow_vlm_fallback:
            vlm_res = self._vlm.find_element(desc, window_query=window_query)
            return ResolvedTarget(
                grounding=vlm_res,
                source="vlm" if vlm_res.found else "none",
            )

        return ResolvedTarget(
            grounding=GroundingResult(found=False, label=desc, error="Not found locally"),
            source="none",
        )

    def _try_uia(self, description: str) -> Optional[ResolvedTarget]:
        try:
            bounds = self._uia._bounds_provider()  # noqa: SLF001 - injected ScreenBounds provider
            win_token, items = self._uia.snapshot(bounds=bounds)
            if not win_token or not items:
                return None
            match = find_label(items, description)
            if match is None:
                return None

            x_px = int(bounds.x + (match.x * bounds.width) / 1000.0)
            y_px = int(bounds.y + (match.y * bounds.height) / 1000.0)
            box_2d = [
                round(match.top),
                round(match.left),
                round(match.top + match.h),
                round(match.left + match.w),
            ]
            return ResolvedTarget(
                grounding=GroundingResult(
                    found=True,
                    x=x_px,
                    y=y_px,
                    box_2d=box_2d,
                    label=match.name,
                    confidence="high",
                    element_type=match.role,
                ),
                source="uia",
                uia_window=win_token,
                uia_control=match.target.get("control"),
            )
        except Exception as e:
            logger.debug("UIA resolution skipped: %s", e)
            return None

    def _try_local_ocr(self, description: str) -> Optional[ResolvedTarget]:
        try:
            png_bytes, left, top, width, height = self._capture()
            lines = self._ocr.recognize_png_bytes(png_bytes)
            if not lines:
                return None
            norm_pt = match_ocr_label(lines, description, width, height)
            if norm_pt is None:
                return None

            x_norm, y_norm = norm_pt
            x_px = int(left + (x_norm * width) / 1000.0)
            y_px = int(top + (y_norm * height) / 1000.0)
            return ResolvedTarget(
                grounding=GroundingResult(
                    found=True,
                    x=x_px,
                    y=y_px,
                    box_2d=[y_norm, x_norm, y_norm, x_norm],
                    label=description,
                    confidence="high",
                    element_type="ocr_label",
                ),
                source="local_ocr",
            )
        except Exception as e:
            logger.debug("Local OCR resolution skipped: %s", e)
            return None


_RESOLVER_LOCK = threading.Lock()
_RESOLVER_INSTANCE: Optional[HybridTargetResolver] = None


def get_hybrid_resolver() -> HybridTargetResolver:
    """Thread-safe singleton accessor for HybridTargetResolver."""
    global _RESOLVER_INSTANCE
    with _RESOLVER_LOCK:
        if _RESOLVER_INSTANCE is None:
            _RESOLVER_INSTANCE = HybridTargetResolver()
        return _RESOLVER_INSTANCE
