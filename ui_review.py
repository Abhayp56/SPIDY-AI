"""
ui_review.py — PyQt6 Visual Risk-Gated Review Sheet.

Adapted from Opensky's `app/controls/review.js`: displays a cropped 240x108
preview of the target region with a red reticle, the proposed action label,
and Allow / Cancel buttons before executing sensitive actions.
"""
from __future__ import annotations

import io
import threading
from typing import Optional

try:
    from PyQt6.QtCore import QThread, Qt, pyqtSignal
    from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
    from PyQt6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
    _HAS_PYQT = True
except ImportError:
    _HAS_PYQT = False


if _HAS_PYQT:
    class ReviewSheet(QWidget):
        """Floating night-blue approval sheet showing target crop + Allow/Cancel."""

        _ask_sig = pyqtSignal(str, str, bytes, object)

        def __init__(self):
            super().__init__()
            self._result = False
            self._event: Optional[threading.Event] = None

            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setStyleSheet(
                "background-color: #0b1222; color: #f8fafc; "
                "border: 1px solid #38bdf8; border-radius: 12px;"
            )
            layout = QVBoxLayout(self)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(10)

            self._title = QLabel("Allow this action?")
            self._title.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
            self._title.setStyleSheet("border: none;")
            layout.addWidget(self._title)

            self._detail = QLabel("")
            self._detail.setFont(QFont("Segoe UI", 9))
            self._detail.setStyleSheet("color: #94a3b8; border: none;")
            self._detail.setWordWrap(True)
            layout.addWidget(self._detail)

            self._preview = QLabel()
            self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._preview.setStyleSheet("border: 1px solid #1e293b; border-radius: 6px;")
            layout.addWidget(self._preview)

            btns = QHBoxLayout()
            self._cancel_btn = QPushButton("Don't allow")
            self._cancel_btn.setStyleSheet(
                "background-color: #1e293b; color: #e2e8f0; padding: 6px 14px; border-radius: 8px;"
            )
            self._cancel_btn.clicked.connect(lambda: self._finish(False))

            self._allow_btn = QPushButton("Allow")
            self._allow_btn.setStyleSheet(
                "background-color: #f8fafc; color: #0b1222; font-weight: 600; padding: 6px 16px; border-radius: 8px;"
            )
            self._allow_btn.clicked.connect(lambda: self._finish(True))

            btns.addWidget(self._cancel_btn)
            btns.addWidget(self._allow_btn)
            layout.addLayout(btns)

            self._ask_sig.connect(self._on_ask)

        def ask(
            self,
            title: str,
            detail: str,
            png_bytes: bytes = b"",
            timeout: float = 20.0,
        ) -> bool:
            """Block caller thread until user clicks Allow/Cancel or timeout expires."""
            if QApplication.instance() is None:
                return True
            ev = threading.Event()
            self._ask_sig.emit(title, detail, png_bytes, ev)
            if not ev.wait(timeout=timeout):
                return False
            return self._result

        def _on_ask(self, title: str, detail: str, png_bytes: bytes, ev: threading.Event) -> None:
            self._event = ev
            self._result = False
            self._title.setText(title)
            self._detail.setText(detail)
            if png_bytes:
                img = QImage.fromData(png_bytes)
                pix = QPixmap.fromImage(img)
                painter = QPainter(pix)
                painter.setPen(QPen(QColor(239, 68, 68, 230), 2.0))
                cx, cy = pix.width() // 2, pix.height() // 2
                painter.drawEllipse(cx - 10, cy - 10, 20, 20)
                painter.end()
                self._preview.setPixmap(pix)
                self._preview.show()
            else:
                self._preview.hide()
            self.adjustSize()
            self.show()
            self.raise_()

        def _finish(self, allowed: bool) -> None:
            self._result = allowed
            self.hide()
            if self._event is not None:
                self._event.set()
else:
    class ReviewSheet:  # type: ignore[no-redef]
        def ask(self, title: str, detail: str, png_bytes: bytes = b"", timeout: float = 20.0) -> bool:
            return True


_REV_LOCK = threading.Lock()
_REV_INSTANCE: Optional[ReviewSheet] = None


def get_review_sheet() -> Optional[ReviewSheet]:
    """Thread-safe singleton accessor (None if no QApplication or off main thread)."""
    global _REV_INSTANCE
    if _HAS_PYQT:
        app = QApplication.instance()
        if app is None:
            return None
        with _REV_LOCK:
            if _REV_INSTANCE is None:
                if QThread.currentThread() != app.thread():
                    return None
                _REV_INSTANCE = ReviewSheet()
            return _REV_INSTANCE
    with _REV_LOCK:
        if _REV_INSTANCE is None:
            _REV_INSTANCE = ReviewSheet()
        return _REV_INSTANCE
