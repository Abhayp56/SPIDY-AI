"""
core/opensky_hands/loop_guard.py — Action Loop & Failure Circuit Breaker.

Adapted from ASTRA's `showcase/tauri/sidecar/loopguard.mjs`:
  - Tracks consecutive identical tool calls whose output/screen-signal did not change.
    After `LOOP_LIMIT` (3) unchanged repeats, refuses the next identical call and
    forces the model to re-observe or switch strategy.
  - Tracks consecutive `act_in_app` failures (`FAIL_LIMIT` = 3), exempting harmless
    `escape`/`wait` popup-dismissal steps.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Any, Dict, List, Optional

LOOP_LIMIT = 3
FAIL_LIMIT = 3

LOOP_MESSAGE = (
    f"Nothing changed after {LOOP_LIMIT} identical tries: stop repeating this step, "
    "call screen_process or read_window to see what is actually on screen, and try a different approach."
)
STUCK_MESSAGE = (
    "These app steps keep failing: stop, call screen_process or read_window to inspect "
    "what is blocking it, and choose a different approach."
)


def _canonical_key(tool_name: str, args: Dict[str, Any]) -> str:
    try:
        serialized = json.dumps(args or {}, sort_keys=True, ensure_ascii=False)
    except Exception:
        serialized = str(args)
    return f"{tool_name}|{serialized}"


def _digest(text: str) -> str:
    return hashlib.sha1(str(text).encode("utf-8", errors="ignore")).hexdigest()[:12]


def _is_harmless_escape(args: Dict[str, Any]) -> bool:
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        return False
    has_key = False
    for s in steps:
        if not isinstance(s, dict):
            return False
        do = str(s.get("do", "")).lower()
        if do == "wait":
            continue
        if do == "key" and str(s.get("key", "")).strip().lower() in ("esc", "escape"):
            has_key = True
            continue
        return False
    return has_key


class LoopGuard:
    """Thread-safe circuit breaker for repeated unchanged or failing UI actions."""

    def __init__(self, loop_limit: int = LOOP_LIMIT, fail_limit: int = FAIL_LIMIT):
        self._loop_limit = loop_limit
        self._fail_limit = fail_limit
        self._lock = threading.Lock()
        self._last_key: Optional[str] = None
        self._last_sig: Optional[str] = None
        self._repeat_count: int = 0
        self._fail_count: int = 0

    def reset(self) -> None:
        with self._lock:
            self._last_key = None
            self._last_sig = None
            self._repeat_count = 0
            self._fail_count = 0

    def check_before(self, tool_name: str, args: Dict[str, Any]) -> Optional[str]:
        """Return a refusal message if loop/fail limits are exceeded, else None."""
        if _is_harmless_escape(args):
            return None
        key = _canonical_key(tool_name, args)
        with self._lock:
            if self._fail_count >= self._fail_limit:
                return STUCK_MESSAGE
            if self._last_key == key and self._repeat_count >= self._loop_limit:
                return LOOP_MESSAGE
            return None

    def record_after(
        self,
        tool_name: str,
        args: Dict[str, Any],
        result_text: str,
        failed: bool = False,
    ) -> None:
        """Record call outcome and screen-change signal."""
        if _is_harmless_escape(args):
            return
        key = _canonical_key(tool_name, args)
        sig = _digest(result_text)
        with self._lock:
            if failed:
                self._fail_count += 1
            else:
                self._fail_count = 0

            if self._last_key == key and self._last_sig == sig:
                self._repeat_count += 1
            else:
                self._last_key = key
                self._last_sig = sig
                self._repeat_count = 1


_LG_LOCK = threading.Lock()
_LG_INSTANCE: Optional[LoopGuard] = None


def get_loop_guard() -> LoopGuard:
    """Thread-safe singleton accessor for LoopGuard."""
    global _LG_INSTANCE
    with _LG_LOCK:
        if _LG_INSTANCE is None:
            _LG_INSTANCE = LoopGuard()
        return _LG_INSTANCE
