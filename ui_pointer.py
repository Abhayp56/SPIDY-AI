"""
ui_pointer.py — Click-through PyQt6 Virtual Blue Pointer Overlay.

Adapted from Opensky's `app/pointer.js`: renders a glowing sky-blue virtual
pointer and click ripple at target coordinates without stealing focus.
Thread-safe via `pyqtSignal` and safely no-ops without a QApplication.
"""
from __future__ import annotations

import threading
from typing import Optional

try:
    from PyQt6.QtCore import QPointF, Qt, QTimer, pyqtSignal
    from PyQt6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
    from PyQt6.QtWidgets import QApplication, QWidget
    _HAS_PYQT = True
except ImportError:
    _HAS_PYQT = False


if _HAS_PYQT:
    class VirtualPointerOverlay(QWidget):
        """Transparent click-through virtual blue pointer with auto-hide."""

        _move_sig = pyqtSignal(int, int, bool)
        _hide_sig = pyqtSignal()

        def __init__(self):
            super().__init__()
            self._tapped = False
            self._hide_timer = QTimer(self)
            self._hide_timer.setSingleShot(True)
            self._hide_timer.timeout.connect(self.hide)

            self.setFixedSize(64, 64)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self._move_sig.connect(self._on_move)
            self._hide_sig.connect(self._on_hide)

        def point_at(self, x: int, y: int, tap: bool = False) -> None:
            """Thread-safe trigger to show the virtual pointer at (x, y)."""
            if QApplication.instance() is None:
                return
            self._move_sig.emit(int(x), int(y), bool(tap))

        def hide_pointer(self) -> None:
            """Thread-safe trigger to hide the virtual pointer."""
            if QApplication.instance() is None:
                return
            self._hide_sig.emit()

        def _on_move(self, x: int, y: int, tap: bool) -> None:
            self._tapped = tap
            self.move(x - 16, y - 16)
            self.show()
            self.update()
            self._hide_timer.start(1600)

        def _on_hide(self) -> None:
            self._hide_timer.stop()
            self.hide()

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            # Outer ripple ring
            ring_color = QColor(56, 189, 248, 220 if self._tapped else 140)
            painter.setPen(QPen(ring_color, 2.5 if self._tapped else 1.8))
            painter.setBrush(QBrush(QColor(56, 189, 248, 45 if self._tapped else 20)))
            radius = 22 if self._tapped else 14
            painter.drawEllipse(QPointF(16, 16), radius, radius)

            # Blue arrow cursor tip at (16, 16)
            arrow = QPainterPath()
            arrow.moveTo(16, 16)
            arrow.lineTo(16, 36)
            arrow.lineTo(22, 31)
            arrow.lineTo(27, 40)
            arrow.lineTo(31, 38)
            arrow.lineTo(26, 29)
            arrow.lineTo(33, 28)
            arrow.closeSubpath()

            painter.setBrush(QBrush(QColor(39, 104, 237, 245)))
            painter.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
            painter.drawPath(arrow)
else:
    class VirtualPointerOverlay:  # type: ignore[no-redef]
        """Headless stub when PyQt6 is unavailable."""

        def point_at(self, x: int, y: int, tap: bool = False) -> None:
            pass

        def hide_pointer(self) -> None:
            pass


_PTR_LOCK = threading.Lock()
_PTR_INSTANCE: Optional[VirtualPointerOverlay] = None


def get_virtual_pointer() -> Optional[VirtualPointerOverlay]:
    """Thread-safe singleton accessor for VirtualPointerOverlay (None if no QApplication)."""
    global _PTR_INSTANCE
    if _HAS_PYQT:
        app = QApplication.instance()
        if app is None:
            return None
        with _PTR_LOCK:
            if _PTR_INSTANCE is None:
                from PyQt6.QtCore import QThread
                if QThread.currentThread() != app.thread():
                    return None
                _PTR_INSTANCE = VirtualPointerOverlay()
            return _PTR_INSTANCE
    with _PTR_LOCK:
        if _PTR_INSTANCE is None:
            _PTR_INSTANCE = VirtualPointerOverlay()
        return _PTR_INSTANCE
