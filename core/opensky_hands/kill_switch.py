"""
core/opensky_hands/kill_switch.py — Global Double-Esc Kill Switch.

Adapted from Opensky's double-Escape abort behavior:
  Pressing Escape twice within 1.0 second immediately aborts any active
  GUI goal, workflow, or click/type sequence without swallowing single-Esc
  presses in normal apps.
"""
from __future__ import annotations

import ctypes
import platform
import threading
import time
from typing import Callable, List, Optional


class KillSwitchTriggeredError(RuntimeError):
    """Raised when the user presses Esc twice to abort an active desktop task."""


class KillSwitch:
    """Thread-safe abort flag and callback registry."""

    def __init__(self):
        self._aborted = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: List[Callable[[], None]] = []

    @property
    def is_aborted(self) -> bool:
        return self._aborted.is_set()

    def reset(self) -> None:
        self._aborted.clear()

    def register_callback(self, cb: Callable[[], None]) -> None:
        with self._lock:
            if cb not in self._callbacks:
                self._callbacks.append(cb)

    def trigger(self) -> None:
        self._aborted.set()
        with self._lock:
            cbs = list(self._callbacks)
        for cb in cbs:
            try:
                cb()
            except Exception:
                pass

    def check(self) -> None:
        if self._aborted.is_set():
            raise KillSwitchTriggeredError("Stopped · Escape pressed twice.")


class DoubleEscMonitor:
    """
    Lightweight Windows global double-Esc detector using GetAsyncKeyState.
    Never hooks or blocks Escape from reaching the foreground application.
    """

    _VK_ESCAPE = 0x1B

    def __init__(
        self,
        kill_switch: KillSwitch,
        window_sec: float = 1.0,
        poll_hz: float = 30.0,
        key_state_fn: Optional[Callable[[], bool]] = None,
    ):
        self._ks = kill_switch
        self._window_sec = window_sec
        self._poll_sec = 1.0 / max(10.0, poll_hz)
        self._key_state_fn = key_state_fn or self._default_esc_down
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._was_down = False
        self._last_press_at = 0.0

    @staticmethod
    def _default_esc_down() -> bool:
        if platform.system() != "Windows":
            return False
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
        except Exception:
            return False

    def feed_edge(self, is_down: bool, now: Optional[float] = None) -> bool:
        """Process one poll sample; returns True if double-Esc triggered."""
        t = time.monotonic() if now is None else now
        triggered = False
        if is_down and not self._was_down:
            if self._last_press_at > 0 and (t - self._last_press_at) <= self._window_sec:
                self._last_press_at = 0.0
                self._ks.trigger()
                triggered = True
            else:
                self._last_press_at = t
        self._was_down = is_down
        return triggered

    def start(self) -> None:
        if platform.system() != "Windows":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="DoubleEscMonitor")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.feed_edge(self._key_state_fn())
            time.sleep(self._poll_sec)


_KS_LOCK = threading.Lock()
_KS_INSTANCE: Optional[KillSwitch] = None


def get_kill_switch() -> KillSwitch:
    """Thread-safe singleton accessor for KillSwitch."""
    global _KS_INSTANCE
    with _KS_LOCK:
        if _KS_INSTANCE is None:
            _KS_INSTANCE = KillSwitch()
        return _KS_INSTANCE
