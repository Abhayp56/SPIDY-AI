"""
ui_numbers.py — Click-through PyQt6 Set-of-Mark Numbered Badges Overlay.

Renders numbered badges (1-48) computed by `core.opensky_hands.numbers`
on a transparent, always-on-top, click-through window. Thread-safe via
`pyqtSignal` and safely no-ops when no QApplication event loop is running.
"""
from __future__ import annotations

import threading
from typing import Any, List, Optional

try:
    from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
    from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen
    from PyQt6.QtWidgets import QApplication, QWidget
    _HAS_PYQT = True
except ImportError:
    _HAS_PYQT = False


if _HAS_PYQT:
    class NumberedOverlay(QWidget):
        """Transparent click-through overlay rendering Set-of-Mark number badges."""

        _show_sig = pyqtSignal(object, object)
        _hide_sig = pyqtSignal()

        def __init__(self):
            super().__init__()
            self._badges: List[Any] = []
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self._show_sig.connect(self._on_show)
            self._hide_sig.connect(self._on_hide)

        def show_badges(self, badges: List[Any], bounds: Any) -> None:
            """Thread-safe trigger to display numbered badges."""
            if QApplication.instance() is None:
                return
            self._show_sig.emit(list(badges), bounds)

        def hide_badges(self) -> None:
            """Thread-safe trigger to hide numbered badges."""
            if QApplication.instance() is None:
                return
            self._hide_sig.emit()

        def _on_show(self, badges: List[Any], bounds: Any) -> None:
            self._badges = badges
            self.setGeometry(
                int(bounds.x),
                int(bounds.y),
                int(bounds.width),
                int(bounds.height),
            )
            self.show()
            self.update()

        def _on_hide(self) -> None:
            self._badges = []
            self.hide()

        def paintEvent(self, event) -> None:  # noqa: N802
            if not self._badges:
                return
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            bg = QBrush(QColor(11, 18, 34, 232))
            border = QPen(QColor(56, 189, 248, 240), 1.6)
            text_pen = QPen(QColor(248, 250, 252))
            font = QFont("Segoe UI", 10, QFont.Weight.Bold)
            painter.setFont(font)

            ox = self.x()
            oy = self.y()
            for badge in self._badges:
                lx = int(badge.x - ox)
                ly = int(badge.y - oy)
                rect = QRect(lx - 13, ly - 13, 26, 26)
                painter.setBrush(bg)
                painter.setPen(border)
                painter.drawRoundedRect(rect, 7, 7)
                painter.setPen(text_pen)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(badge.number))
else:
    class NumberedOverlay:  # type: ignore[no-redef]
        """Headless stub when PyQt6 is unavailable."""

        def show_badges(self, badges: List[Any], bounds: Any) -> None:
            pass

        def hide_badges(self) -> None:
            pass


_OV_LOCK = threading.Lock()
_OV_INSTANCE: Optional[NumberedOverlay] = None


def get_numbers_overlay() -> Optional[NumberedOverlay]:
    """Thread-safe singleton accessor for NumberedOverlay (None if no QApplication)."""
    global _OV_INSTANCE
    if _HAS_PYQT:
        app = QApplication.instance()
        if app is None:
            return None
        with _OV_LOCK:
            if _OV_INSTANCE is None:
                from PyQt6.QtCore import QThread
                if QThread.currentThread() != app.thread():
                    return None
                _OV_INSTANCE = NumberedOverlay()
            return _OV_INSTANCE
    with _OV_LOCK:
        if _OV_INSTANCE is None:
            _OV_INSTANCE = NumberedOverlay()
        return _OV_INSTANCE
