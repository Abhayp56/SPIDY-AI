"""
ui_annotations.py — Click-through PyQt6 On-Screen Annotations (`label`, `box`, `line`).

Adapted from Opensky's `app/label.js` and `app/overlay.js`: renders floating
night-blue callout labels, accent bounding boxes, and pointer lines on screen
at normalized 0-1000 coordinates, auto-hiding after a short duration.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

try:
    from PyQt6.QtCore import QPoint, QRect, QThread, Qt, QTimer, pyqtSignal
    from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
    from PyQt6.QtWidgets import QApplication, QWidget
    _HAS_PYQT = True
except ImportError:
    _HAS_PYQT = False


@dataclass(frozen=True)
class AnnotationSpec:
    """Normalized 0-1000 annotation command."""
    kind: str  # "label" | "box" | "line"
    text: str = ""
    x: int = 500
    y: int = 140
    w: int = 200
    h: int = 120
    x2: int = 600
    y2: int = 200
    duration_ms: int = 4000


if _HAS_PYQT:
    class AnnotationsOverlay(QWidget):
        """Transparent click-through overlay for on-screen labels, boxes, and lines."""

        _show_sig = pyqtSignal(object, object)
        _hide_sig = pyqtSignal()

        def __init__(self):
            super().__init__()
            self._spec: Optional[AnnotationSpec] = None
            self._hide_timer = QTimer(self)
            self._hide_timer.setSingleShot(True)
            self._hide_timer.timeout.connect(self.hide)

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

        def show_annotation(self, spec: AnnotationSpec, bounds: object) -> None:
            if QApplication.instance() is None:
                return
            self._show_sig.emit(spec, bounds)

        def hide_annotation(self) -> None:
            if QApplication.instance() is None:
                return
            self._hide_sig.emit()

        def _on_show(self, spec: AnnotationSpec, bounds: object) -> None:
            self._spec = spec
            self.setGeometry(
                int(getattr(bounds, "x", 0)),
                int(getattr(bounds, "y", 0)),
                int(getattr(bounds, "width", 1920)),
                int(getattr(bounds, "height", 1080)),
            )
            self.show()
            self.update()
            self._hide_timer.start(max(500, spec.duration_ms))

        def _on_hide(self) -> None:
            self._hide_timer.stop()
            self._spec = None
            self.hide()

        def paintEvent(self, event) -> None:  # noqa: N802
            if self._spec is None:
                return
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            w_px, h_px = max(1, self.width()), max(1, self.height())
            s = self._spec

            if s.kind == "box":
                rx = int((s.x * w_px) / 1000)
                ry = int((s.y * h_px) / 1000)
                rw = max(8, int((s.w * w_px) / 1000))
                rh = max(8, int((s.h * h_px) / 1000))
                painter.setPen(QPen(QColor(56, 189, 248, 240), 2.5))
                painter.setBrush(QBrush(QColor(56, 189, 248, 28)))
                painter.drawRoundedRect(QRect(rx, ry, rw, rh), 8, 8)
                if s.text:
                    self._draw_pill(painter, rx, max(24, ry - 18), s.text)
            elif s.kind == "line":
                p1 = QPoint(int((s.x * w_px) / 1000), int((s.y * h_px) / 1000))
                p2 = QPoint(int((s.x2 * w_px) / 1000), int((s.y2 * h_px) / 1000))
                painter.setPen(QPen(QColor(56, 189, 248, 240), 3.0))
                painter.drawLine(p1, p2)
                if s.text:
                    self._draw_pill(painter, p2.x(), p2.y(), s.text)
            else:
                px = int((s.x * w_px) / 1000)
                py = int((s.y * h_px) / 1000)
                self._draw_pill(painter, px, py, s.text or "Spidy")

        @staticmethod
        def _draw_pill(painter: QPainter, cx: int, cy: int, text: str) -> None:
            font = QFont("Segoe UI", 12, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(text) + 28
            th = fm.height() + 14
            rect = QRect(cx - tw // 2, cy - th // 2, tw, th)
            painter.setBrush(QBrush(QColor(11, 18, 34, 238)))
            painter.setPen(QPen(QColor(56, 189, 248, 235), 1.6))
            painter.drawRoundedRect(rect, 10, 10)
            painter.setPen(QPen(QColor(248, 250, 252)))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
else:
    class AnnotationsOverlay:  # type: ignore[no-redef]
        def show_annotation(self, spec: AnnotationSpec, bounds: object) -> None:
            pass

        def hide_annotation(self) -> None:
            pass


_ANN_LOCK = threading.Lock()
_ANN_INSTANCE: Optional[AnnotationsOverlay] = None


def get_annotations_overlay() -> Optional[AnnotationsOverlay]:
    """Thread-safe singleton accessor (returns None if no QApplication or off main thread)."""
    global _ANN_INSTANCE
    if _HAS_PYQT:
        app = QApplication.instance()
        if app is None:
            return None
        with _ANN_LOCK:
            if _ANN_INSTANCE is None:
                if QThread.currentThread() != app.thread():
                    return None
                _ANN_INSTANCE = AnnotationsOverlay()
            return _ANN_INSTANCE
    with _ANN_LOCK:
        if _ANN_INSTANCE is None:
            _ANN_INSTANCE = AnnotationsOverlay()
        return _ANN_INSTANCE
