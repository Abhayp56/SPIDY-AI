"""
core/opensky_hands/review.py — Action Risk Classification & Visual Review Gate.

Adapted from Opensky's `app/controls/cost.js` and `app/controls/review.js`:
  - Classifies actions into "safe" | "sensitive" | "high".
  - Supports configurable `ask_before` policy:
      "never"     -> auto-allow (default, preserves S.P.I.D.Y.'s voice-first speed)
      "high_only" -> prompt only for destructive/send/pay actions
      "sensitive" -> prompt for clicks, typing, shortcuts, recording
      "always"    -> prompt for every action
  - When prompted, verifies `patches_match()` after approval so a shifted UI
    target is never clicked.
"""
from __future__ import annotations

import io
import re
from typing import Any, Callable, Optional

from PIL import Image

from core.opensky_hands.guard import patches_match

_SAFE_ACTIONS = frozenset({
    "find",
    "locate",
    "inspect",
    "point",
    "hover",
    "move_to",
    "scroll",
    "open",
    "show_numbers",
    "hide_numbers",
    "label",
    "list_workflows",
    "wait",
})

_HIGH_RISK_RE = re.compile(
    r"\b(?:delete|remove|erase|pay|purchase|checkout|buy|send|submit|transfer|format)\b",
    re.IGNORECASE,
)


def classify_action_risk(action: str, detail: str = "") -> str:
    """Return 'safe', 'sensitive', or 'high' for the proposed desktop action."""
    act = (action or "").strip().lower()
    if _HIGH_RISK_RE.search(f"{act} {detail}"):
        return "high"
    if act in _SAFE_ACTIONS:
        return "safe"
    return "sensitive"


def needs_review(action: str, detail: str = "", policy: str = "never") -> bool:
    """Return True if `policy` requires user approval for `action`."""
    pol = (policy or "never").strip().lower()
    if pol == "never":
        return False
    if pol == "always":
        return True
    risk = classify_action_risk(action, detail)
    if pol == "high_only":
        return risk == "high"
    if pol == "sensitive":
        return risk in ("sensitive", "high")
    return False


def request_visual_review(
    action: str,
    detail: str,
    before_patch: Optional[Image.Image] = None,
    patch_recapturer: Optional[Callable[[], Optional[Image.Image]]] = None,
    policy: str = "never",
    review_ui: Any = None,
) -> tuple[bool, str]:
    """
    Gate an action behind the visual ReviewSheet when `policy` requires it.
    Returns (allowed, reason). Verifies pixels didn't shift during approval.
    """
    if not needs_review(action, detail, policy=policy):
        return True, ""

    ui = review_ui
    if ui is None:
        from ui_review import get_review_sheet
        ui = get_review_sheet()
    if ui is None:
        return True, ""

    png_bytes = b""
    if before_patch is not None:
        buf = io.BytesIO()
        before_patch.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    allowed = ui.ask(f"Allow {action}?", detail, png_bytes=png_bytes)
    if not allowed:
        return False, f"Cancelled · User declined {action}."

    if before_patch is not None and patch_recapturer is not None:
        after_patch = patch_recapturer()
        if not patches_match(before_patch, after_patch):
            return False, "Paused · The target moved while waiting for approval."

    return True, ""
