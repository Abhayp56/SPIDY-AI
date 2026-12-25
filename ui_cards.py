"""ASTRA-style visual explanation cards overlay for S.P.I.D.Y. AI.

Architecture:
- Mirrors ASTRA (`glass.js`, `agent-cards.js`, `ink.js`):
  - Stepped 8px chamfered dark-glass chrome (`#141418` @ 97%, `#C9C9D2` border,
    `#FFFFFF` top glint, 28px header bar with two 5x5 indicator squares).
  - Corner-grow entrance (`0.30s` cubic ease-out) + staggered item reveal +
    smooth fade-out (`0.28s`).
  - Zero scrollbars anywhere: cards auto-size to fit all content cleanly
    (widening from 380px to 460px/520px when needed), and tables stretch
    columns cleanly with exact fitted height.
  - Professional monochrome white/silver typographic hierarchy:
    `heading` (19px ExtraBold `#FFFFFF`) -> `summary` (13px `#F2F2F7`) ->
    `items`/`cells` (12px `#DCDCE6`, Col 0 `#FFFFFF`) -> `headers`/`labels`
    (10px `#9E9EAA`) -> `sources` (9.5px `#848490`).
  - Custom-painted `_AstraFlowCanvas` (progressive curved links, arrowheads,
    live moving `4x4` white flow pulses) and `_AstraDrawCanvas` (progressive
    hand-drawn `circle`, `rect`, `arrow`, `line`, `text` diagrams).
  - Multi-card stack (`MAX_VISIBLE_CARDS = 4`) docked on the right side of the
    screen with smooth cubic reflow.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from PyQt6.QtCore import (
        QEasingCurve,
        QObject,
        QPoint,
        QPointF,
        QPropertyAnimation,
        QRectF,
        Qt,
        QThread,
        QTimer,
        pyqtSignal,
    )
    from PyQt6.QtGui import (
        QColor,
        QFont,
        QFontMetrics,
        QPainter,
        QPainterPath,
        QPen,
        QTextOption,
    )
    from PyQt6.QtWidgets import (
        QApplication,
        QFrame,
        QGraphicsOpacityEffect,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QPushButton,
        QStyledItemDelegate,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    _PYQT_AVAILABLE = True
except ImportError:  # pragma: no cover - headless/minimal environments
    _PYQT_AVAILABLE = False


VALID_CARD_KINDS = ("card", "list", "table", "note", "flow", "draw", "math", "bars")
MAX_VISIBLE_CARDS = 4

# Professional monochrome white/silver hierarchy (lightest -> darkest white)
_MONO_PURE = "#FFFFFF"
_MONO_BRIGHT = "#F2F2F7"
_MONO_BODY = "#DCDCE6"
_MONO_MUTED = "#A6A6B2"
_MONO_QUIET = "#848490"

_TONE_HEX = {
    "neutral": "#C9C9D2",
    "cyan": "#F2F2F7",
    "lime": "#E2E2EC",
    "amber": "#D4D4E0",
    "coral": "#B8B8C6",
}


@dataclass(frozen=True)
class FlowNodeSpec:
    """Node in an ASTRA-style flowchart."""

    id: str
    label: str
    shape: str = "step"  # round | step | diamond
    tone: str = "neutral"


@dataclass(frozen=True)
class FlowLinkSpec:
    """Directed link in an ASTRA-style flowchart."""

    src: str
    dst: str
    label: str = ""
    flow: bool = True


@dataclass(frozen=True)
class DrawShapeSpec:
    """Vector primitive for ASTRA-style progressive diagram drawing (0..1000 coords)."""

    type: str  # circle | rect | line | arrow | text
    x: float = 500.0
    y: float = 500.0
    x2: float = 700.0
    y2: float = 500.0
    r: float = 120.0
    w: float = 240.0
    h: float = 120.0
    label: str = ""
    dashed: bool = False


@dataclass(frozen=True)
class MathStepSpec:
    """Single worked math step (ASTRA math card)."""

    tex: str
    note: str = ""


@dataclass(frozen=True)
class BarItemSpec:
    """Single labeled numeric bar (ASTRA bars card)."""

    label: str
    value: float


@dataclass(frozen=True)
class ExplainCardSpec:
    """Immutable specification for a visual explanation card."""

    kind: str = "card"
    title: str = "explanation"
    heading: str = ""
    summary: str = ""
    items: List[str] = field(default_factory=list)
    columns: List[str] = field(default_factory=list)
    rows: List[List[str]] = field(default_factory=list)
    nodes: List[FlowNodeSpec] = field(default_factory=list)
    links: List[FlowLinkSpec] = field(default_factory=list)
    shapes: List[DrawShapeSpec] = field(default_factory=list)
    steps: List[MathStepSpec] = field(default_factory=list)
    bars: List[BarItemSpec] = field(default_factory=list)
    unit: str = ""
    direction: str = "down"
    sources: List[str] = field(default_factory=list)
    tone: str = "neutral"
    duration_sec: float = 34.0
    replace: bool = False

    @classmethod
    def from_args(cls, **kwargs: Any) -> "ExplainCardSpec":
        """Normalize raw tool arguments into a validated ExplainCardSpec."""
        raw_kind = str(kwargs.get("kind") or "card").strip().lower()
        kind = raw_kind if raw_kind in VALID_CARD_KINDS else "card"
        title = str(kwargs.get("title") or "explanation").strip() or "explanation"
        heading = str(kwargs.get("heading") or "").strip()
        summary = str(kwargs.get("summary") or "").strip()

        raw_items = kwargs.get("items") or []
        items = [str(item).strip() for item in raw_items if str(item).strip()]

        raw_cols = kwargs.get("columns") or []
        columns = [str(c).strip() for c in raw_cols if str(c).strip()]

        raw_rows = kwargs.get("rows") or []
        rows: List[List[str]] = []
        for row in raw_rows:
            if isinstance(row, (list, tuple)):
                rows.append([str(cell).strip() for cell in row])
            elif str(row).strip():
                rows.append([str(row).strip()])

        nodes = _parse_flow_nodes(kwargs.get("nodes") or [], items)
        links = _parse_flow_links(kwargs.get("links") or [], nodes)
        shapes = _parse_draw_shapes(kwargs.get("shapes") or [])
        steps = _parse_math_steps(kwargs.get("steps") or [], items)
        bars = _parse_bar_items(kwargs.get("bars") or [])
        unit = str(kwargs.get("unit") or "").strip()
        direction = "right" if str(kwargs.get("direction") or "down").strip().lower() == "right" else "down"

        raw_sources = kwargs.get("sources") or []
        sources = [str(s).strip() for s in raw_sources if str(s).strip()]

        raw_tone = str(kwargs.get("tone") or "neutral").strip().lower()
        tone = raw_tone if raw_tone in _TONE_HEX else "neutral"
        try:
            duration_sec = float(kwargs.get("duration_sec", 34.0))
        except (TypeError, ValueError):
            duration_sec = 34.0
        duration_sec = max(0.0, min(duration_sec, 120.0))
        replace = bool(kwargs.get("replace", False))

        return cls(
            kind=kind,
            title=title,
            heading=heading,
            summary=summary,
            items=items,
            columns=columns,
            rows=rows,
            nodes=nodes,
            links=links,
            shapes=shapes,
            steps=steps,
            bars=bars,
            unit=unit,
            direction=direction,
            sources=sources,
            tone=tone,
            duration_sec=duration_sec,
            replace=replace,
        )


def _parse_flow_nodes(raw_nodes: Any, fallback_items: List[str]) -> List[FlowNodeSpec]:
    nodes: List[FlowNodeSpec] = []
    if isinstance(raw_nodes, list) and raw_nodes:
        for idx, raw in enumerate(raw_nodes):
            if isinstance(raw, dict):
                nid = str(raw.get("id") or f"n{idx}").strip()
                label = str(raw.get("label") or raw.get("text") or nid).strip()
                shape = str(raw.get("shape") or "step").strip().lower()
                if shape not in ("round", "step", "diamond"):
                    shape = "step"
                tone = str(raw.get("tone") or "neutral").strip().lower()
                if tone not in _TONE_HEX:
                    tone = "neutral"
                nodes.append(FlowNodeSpec(id=nid, label=label, shape=shape, tone=tone))
            elif str(raw).strip():
                nodes.append(FlowNodeSpec(id=f"n{idx}", label=str(raw).strip()))
        return nodes

    for idx, text in enumerate(fallback_items):
        if idx == 0 or idx == len(fallback_items) - 1:
            shape = "round"
            tone = "cyan" if idx == 0 else "lime"
        else:
            shape = "step"
            tone = "neutral"
        nodes.append(FlowNodeSpec(id=f"n{idx}", label=text, shape=shape, tone=tone))
    return nodes


def _parse_flow_links(raw_links: Any, nodes: List[FlowNodeSpec]) -> List[FlowLinkSpec]:
    links: List[FlowLinkSpec] = []
    if isinstance(raw_links, list) and raw_links:
        for raw in raw_links:
            if isinstance(raw, dict):
                src = str(raw.get("from") or raw.get("src") or "").strip()
                dst = str(raw.get("to") or raw.get("dst") or "").strip()
                if src and dst:
                    links.append(
                        FlowLinkSpec(
                            src=src,
                            dst=dst,
                            label=str(raw.get("label") or "").strip(),
                            flow=bool(raw.get("flow", True)),
                        )
                    )
        return links

    for idx in range(len(nodes) - 1):
        links.append(FlowLinkSpec(src=nodes[idx].id, dst=nodes[idx + 1].id, flow=True))
    return links


def _parse_draw_shapes(raw_shapes: Any) -> List[DrawShapeSpec]:
    shapes: List[DrawShapeSpec] = []
    if not isinstance(raw_shapes, list):
        return shapes
    for raw in raw_shapes:
        if not isinstance(raw, dict):
            continue
        stype = str(raw.get("type") or "circle").strip().lower()
        if stype not in ("circle", "rect", "line", "arrow", "text"):
            continue
        shapes.append(
            DrawShapeSpec(
                type=stype,
                x=float(raw.get("x", 500)),
                y=float(raw.get("y", 500)),
                x2=float(raw.get("x2", 700)),
                y2=float(raw.get("y2", 500)),
                r=float(raw.get("r", 120)),
                w=float(raw.get("w", 240)),
                h=float(raw.get("h", 120)),
                label=str(raw.get("label") or raw.get("text") or "").strip(),
                dashed=bool(raw.get("dashed", False)),
            )
        )
    return shapes


def _parse_math_steps(raw_steps: Any, fallback_items: List[str]) -> List[MathStepSpec]:
    steps: List[MathStepSpec] = []
    if isinstance(raw_steps, list) and raw_steps:
        for raw in raw_steps:
            if isinstance(raw, dict):
                tex = str(raw.get("tex") or raw.get("eq") or raw.get("equation") or raw.get("text") or "").strip()
                note = str(raw.get("note") or raw.get("why") or "").strip()
                if tex:
                    steps.append(MathStepSpec(tex=tex, note=note))
            elif str(raw).strip():
                steps.append(MathStepSpec(tex=str(raw).strip()))
        return steps
    for item in fallback_items:
        steps.append(MathStepSpec(tex=item))
    return steps


def _parse_bar_items(raw_bars: Any) -> List[BarItemSpec]:
    bars: List[BarItemSpec] = []
    if not isinstance(raw_bars, list):
        return bars
    for raw in raw_bars:
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or raw.get("name") or "").strip()
        try:
            val = float(raw.get("value", 0))
        except (TypeError, ValueError):
            continue
        if label:
            bars.append(BarItemSpec(label=label, value=val))
    return bars


_SUPERSCRIPTS = str.maketrans("0123456789+-=()nijk", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱʲᵏ")
_SUBSCRIPTS = str.maketrans("0123456789+-=()aeoxijk", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓᵢⱼₖ")
_TEX_SYMBOLS = (
    (r"\times", "×"),
    (r"\cdot", "·"),
    (r"\pm", "±"),
    (r"\le", "≤"),
    (r"\leq", "≤"),
    (r"\ge", "≥"),
    (r"\geq", "≥"),
    (r"\ne", "≠"),
    (r"\neq", "≠"),
    (r"\approx", "≈"),
    (r"\infty", "∞"),
    (r"\pi", "π"),
    (r"\alpha", "α"),
    (r"\beta", "β"),
    (r"\gamma", "γ"),
    (r"\theta", "θ"),
    (r"\lambda", "λ"),
    (r"\Delta", "Δ"),
    (r"\Sigma", "Σ"),
    (r"\sum", "Σ"),
    (r"\int", "∫"),
    (r"\to", "→"),
    (r"\rightarrow", "→"),
    (r"\left(", "("),
    (r"\right)", ")"),
    (r"\left[", "["),
    (r"\right]", "]"),
)


def format_math_tex(tex: str) -> str:
    """Convert common LaTeX math expressions into crisp Unicode display text."""
    s = (tex or "").strip().strip("$")
    for _ in range(3):
        s = re.sub(r"\\text\{([^{}]+)\}", r"\1", s)
        s = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", s)
        s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
    for cmd, sym in _TEX_SYMBOLS:
        s = s.replace(cmd, sym)
    s = re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(_SUPERSCRIPTS), s)
    s = re.sub(r"\^([0-9nijk])", lambda m: m.group(1).translate(_SUPERSCRIPTS), s)
    s = re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(_SUBSCRIPTS), s)
    s = re.sub(r"_([0-9aeoxijk])", lambda m: m.group(1).translate(_SUBSCRIPTS), s)
    return re.sub(r"\s+", " ", s).strip()


def format_number(val: float) -> str:
    """Format numbers compactly like ASTRA (`1.2B`, `4.5M`, `1,250`, `3.14`)."""
    av = abs(val)
    if av >= 1e9:
        return f"{val / 1e9:.2f}".rstrip("0").rstrip(".") + "B"
    if av >= 1e6:
        return f"{val / 1e6:.2f}".rstrip("0").rstrip(".") + "M"
    if float(val).is_integer():
        return f"{int(val):,}"
    if av < 100:
        return f"{val:,.2f}".rstrip("0").rstrip(".")
    return f"{val:,.1f}".rstrip("0").rstrip(".")


def _stepped_path(w: float, h: float, step: float = 8.0, ox: float = 0.0, oy: float = 0.0) -> "QPainterPath":
    """Build ASTRA-style stepped/chamfered corner path (matching glass.js)."""
    s = min(step, w * 0.25, h * 0.25)
    path = QPainterPath()
    path.moveTo(ox + s, oy)
    path.lineTo(ox + w - s, oy)
    path.lineTo(ox + w - s, oy + s)
    path.lineTo(ox + w, oy + s)
    path.lineTo(ox + w, oy + h - s)
    path.lineTo(ox + w - s, oy + h - s)
    path.lineTo(ox + w - s, oy + h)
    path.lineTo(ox + s, oy + h)
    path.lineTo(ox + s, oy + h - s)
    path.lineTo(ox, oy + h - s)
    path.lineTo(ox, oy + s)
    path.lineTo(ox + s, oy + s)
    path.closeSubpath()
    return path


if _PYQT_AVAILABLE:

    class _SteppedCardFrame(QWidget):
        """Paints ASTRA dark-glass stepped chrome with corner-grow animation."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self._open_progress: float = 1.0
            self._fade_alpha: float = 1.0

        def set_anim_state(self, open_progress: float, fade_alpha: float) -> None:
            self._open_progress = max(0.0, min(1.0, open_progress))
            self._fade_alpha = max(0.0, min(1.0, fade_alpha))
            self.update()

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setOpacity(self._fade_alpha)

            full_w = float(self.width())
            full_h = float(self.height())
            if full_w <= 16 or full_h <= 16:
                return

            e = self._open_progress
            w = max(16.0, (full_w - 2.0) * e)
            h = max(16.0, (full_h - 2.0) * e)

            shadow_path = _stepped_path(w, h, 8.0)
            painter.save()
            painter.translate(2, 2)
            painter.fillPath(shadow_path, QColor(8, 8, 10, 155))
            painter.restore()

            body_path = _stepped_path(w, h, 8.0)
            painter.fillPath(body_path, QColor(20, 20, 24, 248))

            painter.setPen(QPen(QColor(201, 201, 210, 230), 1.5))
            painter.drawPath(body_path)

            glint_end = min(w * 0.45, 92.0)
            if glint_end > 14:
                painter.setPen(QPen(QColor(255, 255, 255, 180), 1.0))
                painter.drawLine(12, 1, int(glint_end), 1)

            if e < 0.55 or h < 34:
                return

            header_h = 28
            painter.fillRect(9, 2, max(1, int(w - 18)), header_h - 2, QColor(255, 255, 255, 12))
            painter.setPen(QPen(QColor(62, 62, 69, 255), 1.0))
            painter.drawLine(2, header_h, int(w - 2), header_h)

            painter.fillRect(14, 12, 5, 5, QColor(242, 242, 247, 245))
            painter.fillRect(23, 12, 5, 5, QColor(98, 98, 110, 220))

    class _AstraDrawCanvas(QWidget):
        """Progressive hand-drawn diagram canvas (circle, rect, line, arrow, text)."""

        def __init__(self, shapes: List[DrawShapeSpec], width_px: int, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self._shapes = shapes
            self._age: float = 0.0
            self.setFixedSize(width_px, 210)
            self._timer = QTimer(self)
            self._timer.setInterval(20)
            self._timer.timeout.connect(self._tick)
            self._timer.start()

        def _tick(self) -> None:
            self._age += 0.020
            self.update()
            if self._age > 0.35 + len(self._shapes) * 0.25:
                self._timer.stop()

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w = float(self.width())
            h = float(self.height())

            # Subtle architectural grid background
            painter.setPen(QPen(QColor(255, 255, 255, 14), 1.0))
            for gx in range(20, int(w), 28):
                painter.drawLine(gx, 4, gx, int(h - 4))
            for gy in range(20, int(h), 28):
                painter.drawLine(4, gy, int(w - 4), gy)

            for idx, sh in enumerate(self._shapes):
                u = max(0.0, min(1.0, (self._age - 0.15 - idx * 0.18) / 0.28))
                if u <= 0.0:
                    continue
                painter.save()
                pen = QPen(QColor(_MONO_PURE if idx == 0 else _MONO_BODY), 1.8)
                if sh.dashed:
                    pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)

                sx = (sh.x / 1000.0) * (w - 24) + 12
                sy = (sh.y / 1000.0) * (h - 24) + 12
                if sh.type == "circle":
                    rad = (sh.r / 1000.0) * min(w, h)
                    painter.drawArc(
                        QRectF(sx - rad, sy - rad, rad * 2, rad * 2),
                        90 * 16,
                        -int(360 * 16 * u),
                    )
                    if sh.label and u > 0.7:
                        painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
                        painter.setPen(QColor(_MONO_BRIGHT))
                        painter.drawText(
                            QRectF(sx - rad - 10, sy - 12, rad * 2 + 20, 24),
                            Qt.AlignmentFlag.AlignCenter,
                            sh.label,
                        )
                elif sh.type == "rect":
                    rw = (sh.w / 1000.0) * (w - 24)
                    rh = (sh.h / 1000.0) * (h - 24)
                    painter.setOpacity(u)
                    painter.fillRect(QRectF(sx - rw / 2, sy - rh / 2, rw, rh), QColor(255, 255, 255, 16))
                    painter.drawRect(QRectF(sx - rw / 2, sy - rh / 2, rw, rh))
                    if sh.label:
                        painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
                        painter.setPen(QColor(_MONO_PURE))
                        painter.drawText(
                            QRectF(sx - rw / 2 + 4, sy - rh / 2 + 2, rw - 8, rh - 4),
                            Qt.AlignmentFlag.AlignCenter,
                            sh.label,
                        )
                elif sh.type in ("line", "arrow"):
                    ex = (sh.x2 / 1000.0) * (w - 24) + 12
                    ey = (sh.y2 / 1000.0) * (h - 24) + 12
                    cx = sx + (ex - sx) * u
                    cy = sy + (ey - sy) * u
                    painter.drawLine(QPointF(sx, sy), QPointF(cx, cy))
                    if sh.type == "arrow" and u >= 0.95:
                        ang = math.atan2(ey - sy, ex - sx)
                        for delta in (2.55, -2.55):
                            painter.drawLine(
                                QPointF(ex + math.cos(ang + delta) * 8, ey + math.sin(ang + delta) * 8),
                                QPointF(ex, ey),
                            )
                    if sh.label and u > 0.7:
                        painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                        painter.setPen(QColor(_MONO_MUTED))
                        painter.drawText(QPointF((sx + ex) / 2 + 4, (sy + ey) / 2 - 5), sh.label)
                elif sh.type == "text" and sh.label:
                    painter.setOpacity(u)
                    painter.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
                    painter.setPen(QColor(_MONO_PURE))
                    painter.drawText(QPointF(sx, sy), sh.label)
                painter.restore()

    class _AstraMathCanvas(QWidget):
        """Worked step-by-step math equation renderer (ASTRA `math` card)."""

        def __init__(self, steps: List[MathStepSpec], width_px: int, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self._steps = steps
            self._width_px = width_px
            self._age: float = 0.0
            self._rows: List[Tuple[str, str, float, float]] = []
            self._compute_layout()

            self._timer = QTimer(self)
            self._timer.setInterval(20)
            self._timer.timeout.connect(self._tick)
            self._timer.start()

        def _tick(self) -> None:
            self._age += 0.020
            self.update()
            if self._age > 0.35 + len(self._steps) * 0.25:
                self._timer.stop()

        def _compute_layout(self) -> None:
            eq_font = QFont("Consolas", 13, QFont.Weight.Bold)
            note_font = QFont("Segoe UI", 9, QFont.Weight.Normal)
            eq_fm = QFontMetrics(eq_font)
            note_fm = QFontMetrics(note_font)
            avail = self._width_px - 42
            y = 6.0
            self._rows.clear()
            for st in self._steps:
                eq_txt = format_math_tex(st.tex)
                eq_rect = eq_fm.boundingRect(0, 0, avail, 120, Qt.TextFlag.TextWordWrap, eq_txt)
                note_h = 0.0
                if st.note:
                    nr = note_fm.boundingRect(0, 0, avail, 80, Qt.TextFlag.TextWordWrap, st.note)
                    note_h = float(nr.height()) + 4.0
                row_h = float(eq_rect.height()) + note_h + 14.0
                self._rows.append((eq_txt, st.note, y, row_h))
                y += row_h
            self.setFixedSize(self._width_px, max(44, int(y + 4)))

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            eq_font = QFont("Consolas", 13, QFont.Weight.Bold)
            note_font = QFont("Segoe UI", 9, QFont.Weight.Normal)
            idx_font = QFont("Consolas", 9, QFont.Weight.Bold)

            for idx, (eq_txt, note_txt, y, row_h) in enumerate(self._rows):
                u = max(0.0, min(1.0, (self._age - 0.14 - idx * 0.18) / 0.25))
                if u <= 0.0:
                    continue
                painter.save()
                painter.setOpacity(u)

                # Subtle step pill background
                painter.fillRect(QRectF(0, y, self._width_px, row_h - 6), QColor(255, 255, 255, 11))
                painter.fillRect(QRectF(0, y, 2.5, row_h - 6), QColor(_MONO_PURE))

                # Step index
                painter.setFont(idx_font)
                painter.setPen(QColor(_MONO_MUTED))
                painter.drawText(QRectF(10, y + 6, 26, 20), Qt.AlignmentFlag.AlignLeft, f"{idx + 1:02d}")

                # Equation
                painter.setFont(eq_font)
                painter.setPen(QColor(_MONO_PURE))
                eq_opt = QTextOption(Qt.AlignmentFlag.AlignLeft)
                eq_opt.setWrapMode(QTextOption.WrapMode.WordWrap)
                eq_h = row_h - 14 - (18 if note_txt else 0)
                painter.drawText(QRectF(36, y + 4, self._width_px - 44, max(22.0, eq_h)), eq_txt, eq_opt)

                # Note underneath
                if note_txt:
                    painter.setFont(note_font)
                    painter.setPen(QColor(_MONO_MUTED))
                    painter.drawText(
                        QRectF(36, y + row_h - 24, self._width_px - 44, 18),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        note_txt,
                    )
                painter.restore()

    class _AstraBarsCanvas(QWidget):
        """Horizontal numeric comparison chart (ASTRA `bars` card)."""

        def __init__(
            self,
            bars: List[BarItemSpec],
            unit: str,
            width_px: int,
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._bars = bars
            self._unit = f" {unit}" if unit else ""
            self._width_px = width_px
            self._age: float = 0.0
            self._top_val = max((abs(b.value) for b in bars), default=1.0) or 1.0
            self._row_h = 28
            self.setFixedSize(width_px, max(44, len(bars) * self._row_h + 12))

            self._timer = QTimer(self)
            self._timer.setInterval(20)
            self._timer.timeout.connect(self._tick)
            self._timer.start()

        def _tick(self) -> None:
            self._age += 0.020
            self.update()
            if self._age > 0.8 + len(self._bars) * 0.12:
                self._timer.stop()

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            lbl_font = QFont("Consolas", 9, QFont.Weight.Normal)
            val_font = QFont("Consolas", 9, QFont.Weight.Bold)
            lbl_fm = QFontMetrics(lbl_font)
            val_fm = QFontMetrics(val_font)

            val_strs = [f"{format_number(b.value)}{self._unit}" for b in self._bars]
            val_w = max((val_fm.horizontalAdvance(v) for v in val_strs), default=40) + 10
            lab_w = min(145, max((lbl_fm.horizontalAdvance(b.label) for b in self._bars), default=60) + 8)
            x0 = lab_w + 10
            track = max(60, self._width_px - x0 - val_w - 8)

            # Vertical axis line
            painter.setPen(QPen(QColor(_MONO_QUIET), 1.5))
            painter.drawLine(x0 - 2, 4, x0 - 2, len(self._bars) * self._row_h + 4)

            for idx, (bar, vtxt) in enumerate(zip(self._bars, val_strs)):
                y = 6 + idx * self._row_h
                mid_y = y + self._row_h // 2
                u = max(0.0, min(1.0, (self._age - 0.12 - idx * 0.09) / 0.40))
                ease_u = 1.0 - (1.0 - u) ** 3

                painter.setFont(lbl_font)
                painter.setPen(QColor(_MONO_BODY))
                painter.drawText(
                    QRectF(0, y, lab_w, self._row_h),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    bar.label,
                )

                if ease_u <= 0.0:
                    continue

                full_w = max(3.0, (abs(bar.value) / self._top_val) * track)
                bw = max(2.0, full_w * ease_u)
                bar_y = mid_y - 6
                painter.fillRect(QRectF(x0, bar_y, bw, 12), QColor(_MONO_BRIGHT))
                painter.fillRect(QRectF(x0, bar_y, bw, 1.5), QColor(_MONO_PURE))

                if ease_u > 0.75:
                    painter.setFont(val_font)
                    painter.setPen(QColor(_MONO_PURE))
                    painter.drawText(
                        QRectF(x0 + full_w + 8, y, val_w, self._row_h),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        vtxt,
                    )

    class _AstraFlowCanvas(QWidget):
        """Custom-painted ASTRA flow diagram with shaped nodes & live moving pulses."""

        def __init__(
            self,
            nodes: List[FlowNodeSpec],
            links: List[FlowLinkSpec],
            width_px: int,
            direction: str = "down",
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._nodes = nodes
            self._links = links
            self._width_px = width_px
            self._direction = direction
            self._age: float = 0.0
            self._layout_nodes: Dict[str, Tuple[float, float, float, float, FlowNodeSpec]] = {}
            self._layout_links: List[Tuple[FlowLinkSpec, List[QPointF]]] = []
            self._compute_layout()

            self._pulse_timer = QTimer(self)
            self._pulse_timer.setInterval(24)
            self._pulse_timer.timeout.connect(self._tick)
            self._pulse_timer.start()

        def _tick(self) -> None:
            self._age += 0.024
            self.update()

        def _compute_layout(self) -> None:
            if not self._nodes:
                self.setFixedSize(self._width_px, 60)
                return

            layers: Dict[str, int] = {n.id: 0 for n in self._nodes}
            for _ in range(len(self._nodes)):
                changed = False
                for lnk in self._links:
                    if lnk.src in layers and lnk.dst in layers:
                        if layers[lnk.dst] <= layers[lnk.src]:
                            layers[lnk.dst] = layers[lnk.src] + 1
                            changed = True
                if not changed:
                    break

            by_layer: Dict[int, List[FlowNodeSpec]] = {}
            for n in self._nodes:
                by_layer.setdefault(layers.get(n.id, 0), []).append(n)

            font = QFont("Consolas", 10, QFont.Weight.Bold)
            fm = QFontMetrics(font)

            max_cols = max((len(v) for v in by_layer.values()), default=1)
            gap_x = 16.0
            gap_y = 26.0
            pad = 8.0
            avail_w = float(self._width_px) - pad * 2
            node_w = min(260.0, (avail_w - gap_x * max(0, max_cols - 1)) / max(1, max_cols))

            node_sizes: Dict[str, Tuple[float, float]] = {}
            for n in self._nodes:
                rect = fm.boundingRect(0, 0, int(node_w - 22), 200, Qt.TextFlag.TextWordWrap, n.label)
                h = max(34.0, float(rect.height()) + 16.0)
                w = max(110.0, min(node_w, float(rect.width()) + 30.0)) if max_cols > 1 else min(280.0, avail_w)
                node_sizes[n.id] = (w, h)

            layer_dims: Dict[int, Tuple[float, float]] = {}
            for l_idx, group in sorted(by_layer.items()):
                tot_w = sum(node_sizes[n.id][0] for n in group) + gap_x * max(0, len(group) - 1)
                max_h = max(node_sizes[n.id][1] for n in group)
                layer_dims[l_idx] = (tot_w, max_h)

            canvas_w = float(self._width_px)
            cur_y = pad
            self._layout_nodes.clear()
            for l_idx in sorted(by_layer.keys()):
                group = by_layer[l_idx]
                tot_w, max_h = layer_dims[l_idx]
                cur_x = (canvas_w - tot_w) / 2.0
                for n in group:
                    nw, nh = node_sizes[n.id]
                    ny = cur_y + (max_h - nh) / 2.0
                    self._layout_nodes[n.id] = (cur_x, ny, nw, nh, n)
                    cur_x += nw + gap_x
                cur_y += max_h + gap_y

            canvas_h = cur_y - gap_y + pad
            self._layout_links.clear()
            for lnk in self._links:
                if lnk.src not in self._layout_nodes or lnk.dst not in self._layout_nodes:
                    continue
                sx, sy, sw, sh, _ = self._layout_nodes[lnk.src]
                dx, dy, dw, dh, _ = self._layout_nodes[lnk.dst]
                p0 = QPointF(sx + sw / 2.0, sy + sh)
                p3 = QPointF(dx + dw / 2.0, dy)
                mid_y = (p0.y() + p3.y()) / 2.0
                p1 = QPointF(p0.x(), mid_y)
                p2 = QPointF(p3.x(), mid_y)
                self._layout_links.append((lnk, [p0, p1, p2, p3]))

            self.setFixedSize(int(canvas_w), int(max(90.0, canvas_h)))

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            link_pen = QPen(QColor(_MONO_MUTED), 1.8)
            for idx, (lnk, pts) in enumerate(self._layout_links):
                p0, p1, p2, p3 = pts
                draw_u = max(0.0, min(1.0, (self._age - 0.15 - idx * 0.12) / 0.25))
                if draw_u <= 0.0:
                    continue

                path = QPainterPath(p0)
                path.cubicTo(p1, p2, p3)

                painter.save()
                painter.setPen(link_pen)
                if draw_u < 1.0:
                    sub = QPainterPath(p0)
                    steps = 16
                    limit = max(1, int(steps * draw_u))
                    for s in range(1, limit + 1):
                        sub.lineTo(path.pointAtPercent(s / steps))
                    painter.drawPath(sub)
                else:
                    painter.drawPath(path)
                    end = path.pointAtPercent(1.0)
                    prev = path.pointAtPercent(0.88)
                    ang = math.atan2(end.y() - prev.y(), end.x() - prev.x())
                    for delta in (2.55, -2.55):
                        hx = end.x() + math.cos(ang + delta) * 7.5
                        hy = end.y() + math.sin(ang + delta) * 7.5
                        painter.drawLine(QPointF(hx, hy), end)

                    if lnk.flow:
                        total_len = max(24.0, path.length())
                        count = max(1, round(total_len / 44.0))
                        phase = (self._age * 0.85) % 1.0
                        for k in range(count):
                            pct = ((k / count) + phase) % 1.0
                            pt = path.pointAtPercent(pct)
                            painter.fillRect(
                                int(round(pt.x())) - 2,
                                int(round(pt.y())) - 2,
                                4,
                                4,
                                QColor(_MONO_PURE),
                            )

                    if lnk.label:
                        mid = path.pointAtPercent(0.5)
                        painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                        painter.setPen(QColor(_MONO_MUTED))
                        painter.drawText(
                            QRectF(mid.x() + 6, mid.y() - 9, 100, 18),
                            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                            lnk.label,
                        )
                painter.restore()

            node_font = QFont("Consolas", 10, QFont.Weight.Bold)
            painter.setFont(node_font)
            text_opt = QTextOption(Qt.AlignmentFlag.AlignCenter)
            text_opt.setWrapMode(QTextOption.WrapMode.WordWrap)

            for idx, (nid, (x, y, w, h, node)) in enumerate(self._layout_nodes.items()):
                u = max(0.0, min(1.0, (self._age - idx * 0.08) / 0.20))
                if u <= 0.0:
                    continue
                painter.save()
                painter.setOpacity(u)

                if node.shape == "diamond":
                    path = QPainterPath()
                    pts = [
                        (x + 11, y),
                        (x + w - 11, y),
                        (x + w, y + h / 2.0),
                        (x + w - 11, y + h),
                        (x + 11, y + h),
                        (x, y + h / 2.0),
                    ]
                    path.moveTo(*pts[0])
                    for px, py in pts[1:]:
                        path.lineTo(px, py)
                    path.closeSubpath()
                elif node.shape == "round":
                    path = QPainterPath()
                    path.addRoundedRect(QRectF(x, y, w, h), min(h / 2.0, 15.0), min(h / 2.0, 15.0))
                else:
                    path = _stepped_path(w, h, 4.5, ox=x, oy=y)

                border_col = QColor(_MONO_PURE if node.shape == "round" else _TONE_HEX.get(node.tone, "#C9C9D2"))
                fill_col = QColor(255, 255, 255, 22 if node.shape == "round" else 14)
                painter.fillPath(path, fill_col)
                painter.setPen(QPen(border_col, 1.5))
                painter.drawPath(path)

                painter.setPen(QColor(_MONO_PURE))
                painter.drawText(
                    QRectF(x + 8, y + 4, w - 16, h - 8),
                    node.label,
                    text_opt,
                )
                painter.restore()

    class _RowDividerDelegate(QStyledItemDelegate):
        """Draws subtle 1px monochrome bottom dividers without QSS item border warnings."""

        def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802
            super().paint(painter, option, index)
            painter.save()
            painter.setPen(QPen(QColor("#35353D"), 1.0))
            r = option.rect
            painter.drawLine(r.left(), r.bottom(), r.right(), r.bottom())
            painter.restore()

    class _ExplainCardWindow(QWidget):
        """Non-scrollable ASTRA-style card with monochrome typographic hierarchy."""

        def __init__(
            self,
            spec: ExplainCardSpec,
            on_closed: Callable[["_ExplainCardWindow"], None],
        ) -> None:
            super().__init__(None)
            self._on_closed = on_closed
            self._spec = spec
            self._pinned = False
            self._closing = False
            self._drag_pos: Optional[QPoint] = None
            self._anim_age: float = 0.0
            self._close_age: float = 0.0
            self._reveal_widgets: List[tuple[QWidget, QGraphicsOpacityEffect, float]] = []

            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            self._auto_hide_timer = QTimer(self)
            self._auto_hide_timer.setSingleShot(True)
            self._auto_hide_timer.timeout.connect(self.start_close)

            self._anim_timer = QTimer(self)
            self._anim_timer.setInterval(16)
            self._anim_timer.timeout.connect(self._tick_anim)
            self._pos_anim: Optional[QPropertyAnimation] = None
            self._typewriters: List[tuple[QLabel, str, float, float]] = []
            self._summary_lbl: Optional[QLabel] = None

            # Auto-select card width cleanly to avoid vertical cramping or scrolling
            card_w = self._choose_width(spec)
            self.setFixedWidth(card_w)

            root = QVBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)

            self._chrome = _SteppedCardFrame(self)
            root.addWidget(self._chrome)

            chrome_layout = QVBoxLayout(self._chrome)
            chrome_layout.setContentsMargins(16, 4, 16, 16)
            chrome_layout.setSpacing(10)

            # Header row (aligned inside 28px header bar)
            self._header_widget = QWidget(self._chrome)
            self._header_widget.setStyleSheet("background: transparent;")
            self._header_opacity = QGraphicsOpacityEffect(self._header_widget)
            self._header_opacity.setOpacity(0.0)
            self._header_widget.setGraphicsEffect(self._header_opacity)

            header_row = QHBoxLayout(self._header_widget)
            header_row.setContentsMargins(20, 0, 0, 0)
            header_row.setSpacing(8)

            self._header_title = QLabel("", self._header_widget)
            self._header_title.setStyleSheet(
                f"color: {_MONO_MUTED}; font-family: 'Consolas', monospace;"
                " font-size: 10px; font-weight: 700; background: transparent;"
            )
            header_row.addWidget(self._header_title, 1)

            self._header_badge = QLabel("", self._header_widget)
            self._header_badge.setStyleSheet(
                f"color: {_MONO_QUIET}; font-family: 'Consolas', monospace;"
                " font-size: 9.5px; font-weight: 600; background: transparent;"
            )
            header_row.addWidget(self._header_badge)

            self._pin_btn = QPushButton("pin", self._header_widget)
            self._pin_btn.setFixedHeight(18)
            self._pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._pin_btn.setStyleSheet(
                f"QPushButton {{ color: {_MONO_QUIET}; background: transparent; border: none;"
                " font-family: 'Consolas', monospace; font-size: 9.5px; font-weight: 600; padding: 0 4px; }"
                f"QPushButton:hover {{ color: {_MONO_PURE}; }}"
            )
            self._pin_btn.clicked.connect(self._toggle_pin)
            header_row.addWidget(self._pin_btn)

            close_btn = QPushButton("×", self._header_widget)
            close_btn.setFixedSize(20, 20)
            close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            close_btn.setStyleSheet(
                f"QPushButton {{ color: {_MONO_QUIET}; background: transparent; border: none;"
                " font-size: 14px; font-weight: 700; }"
                f"QPushButton:hover {{ color: {_MONO_PURE}; }}"
            )
            close_btn.clicked.connect(self.start_close)
            header_row.addWidget(close_btn)

            chrome_layout.addWidget(self._header_widget)

            # Direct non-scrollable body container
            self._body_container = QWidget(self._chrome)
            self._body_container.setStyleSheet("background: transparent;")
            self._body_layout = QVBoxLayout(self._body_container)
            self._body_layout.setContentsMargins(2, 4, 2, 2)
            self._body_layout.setSpacing(8)
            chrome_layout.addWidget(self._body_container)

            self._populate(spec, inner_width=card_w - 36)

        @staticmethod
        def _choose_width(spec: ExplainCardSpec) -> int:
            if spec.kind == "table" and len(spec.columns) >= 3:
                return 490
            if spec.kind in ("flow", "draw", "math", "bars"):
                return 450
            if len(spec.items) >= 4 or len(spec.summary) > 140:
                return 440
            return 390

        @property
        def is_pinned(self) -> bool:
            return self._pinned

        def _toggle_pin(self) -> None:
            self._pinned = not self._pinned
            self._pin_btn.setText("pinned" if self._pinned else "pin")
            if self._pinned:
                self._auto_hide_timer.stop()

        def _register_reveal(self, widget: QWidget, delay: float) -> None:
            eff = QGraphicsOpacityEffect(widget)
            eff.setOpacity(0.0)
            widget.setGraphicsEffect(eff)
            self._reveal_widgets.append((widget, eff, delay))

        def _register_typewriter(self, label: QLabel, full_text: str, delay: float, cps: float = 68.0) -> None:
            self._typewriters.append((label, full_text, delay, cps))

        def _populate(self, spec: ExplainCardSpec, inner_width: int) -> None:
            self._header_title.setText(spec.title.lower()[:44])
            count = (
                len(spec.rows)
                if spec.kind == "table"
                else (
                    len(spec.nodes)
                    if spec.kind == "flow"
                    else (
                        len(spec.shapes)
                        if spec.kind == "draw"
                        else (
                            len(spec.steps)
                            if spec.kind == "math"
                            else (len(spec.bars) if spec.kind == "bars" else len(spec.items))
                        )
                    )
                )
            )
            badge = f"{spec.kind}" + (f" · {count}" if count else "")
            self._header_badge.setText(badge)

            stagger = 0.22

            if spec.kind == "note":
                bar = QFrame(self._body_container)
                bar.setFixedHeight(2)
                bar.setStyleSheet(f"background: {_MONO_PURE}; border: none;")
                self._body_layout.addWidget(bar)
                self._register_reveal(bar, stagger)
                stagger += 0.04

            if spec.heading:
                head_lbl = QLabel(spec.heading, self._body_container)
                head_lbl.setWordWrap(True)
                head_lbl.setStyleSheet(
                    f"color: {_MONO_PURE}; font-family: 'Segoe UI', sans-serif;"
                    " font-size: 18px; font-weight: 800; line-height: 1.25; background: transparent;"
                )
                self._body_layout.addWidget(head_lbl)
                self._register_reveal(head_lbl, stagger)
                self._register_typewriter(head_lbl, spec.heading, stagger, cps=85.0)
                stagger += 0.08

            if spec.summary:
                summary_lbl = QLabel(spec.summary, self._body_container)
                summary_lbl.setWordWrap(True)
                summary_lbl.setStyleSheet(
                    f"color: {_MONO_BRIGHT}; font-family: 'Consolas', 'Segoe UI', sans-serif;"
                    " font-size: 12.5px; font-weight: 500; line-height: 1.45; background: transparent;"
                )
                self._summary_lbl = summary_lbl
                self._body_layout.addWidget(summary_lbl)
                self._register_reveal(summary_lbl, stagger)
                self._register_typewriter(summary_lbl, spec.summary, stagger, cps=72.0)
                stagger += 0.14

            if spec.kind == "table" and (spec.columns or spec.rows):
                self._render_table(spec, inner_width, stagger)
            elif spec.kind == "flow" and spec.nodes:
                flow_widget = _AstraFlowCanvas(spec.nodes, spec.links, inner_width, spec.direction, self._body_container)
                self._body_layout.addWidget(flow_widget)
                self._register_reveal(flow_widget, stagger)
            elif spec.kind == "draw" and spec.shapes:
                draw_widget = _AstraDrawCanvas(spec.shapes, inner_width, self._body_container)
                self._body_layout.addWidget(draw_widget)
                self._register_reveal(draw_widget, stagger)
            elif spec.kind == "math" and spec.steps:
                math_widget = _AstraMathCanvas(spec.steps, inner_width, self._body_container)
                self._body_layout.addWidget(math_widget)
                self._register_reveal(math_widget, stagger)
            elif spec.kind == "bars" and spec.bars:
                bars_widget = _AstraBarsCanvas(spec.bars, spec.unit, inner_width, self._body_container)
                self._body_layout.addWidget(bars_widget)
                self._register_reveal(bars_widget, stagger)
            elif spec.items:
                self._render_items(spec.items, numbered=(spec.kind == "list"), base_delay=stagger)

            if spec.sources:
                src_lbl = QLabel("SOURCES  " + " · ".join(spec.sources[:4]), self._body_container)
                src_lbl.setWordWrap(True)
                src_lbl.setStyleSheet(
                    f"color: {_MONO_QUIET}; font-family: 'Consolas', monospace;"
                    " font-size: 9.5px; font-weight: 600; padding-top: 4px; background: transparent;"
                )
                self._body_layout.addWidget(src_lbl)
                self._register_reveal(src_lbl, stagger + 0.18)

            self.adjustSize()
            # Lock wrapped heights before clearing text for live typewriter reveal
            for lbl, _, _, _ in self._typewriters:
                lbl.setMinimumHeight(lbl.height())
                lbl.setText("")

        def _render_items(self, items: List[str], numbered: bool, base_delay: float) -> None:
            for idx, text in enumerate(items, start=1):
                row_w = QWidget(self._body_container)
                row_w.setStyleSheet("background: transparent;")
                row_l = QHBoxLayout(row_w)
                row_l.setContentsMargins(0, 1, 0, 1)
                row_l.setSpacing(8)

                prefix_txt = f"{idx:02d}." if numbered else "—"
                prefix_lbl = QLabel(prefix_txt, row_w)
                prefix_lbl.setFixedWidth(24 if numbered else 14)
                prefix_lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                prefix_lbl.setStyleSheet(
                    f"color: {_MONO_PURE}; font-family: 'Consolas', monospace;"
                    " font-size: 11.5px; font-weight: 700; background: transparent;"
                )
                row_l.addWidget(prefix_lbl)

                body_lbl = QLabel(text, row_w)
                body_lbl.setWordWrap(True)
                body_lbl.setStyleSheet(
                    f"color: {_MONO_BODY}; font-family: 'Consolas', 'Segoe UI', sans-serif;"
                    " font-size: 12px; font-weight: 400; line-height: 1.4; background: transparent;"
                )
                row_l.addWidget(body_lbl, 1)

                self._body_layout.addWidget(row_w)
                item_delay = base_delay + (idx - 1) * 0.18
                self._register_reveal(row_w, item_delay)
                self._register_typewriter(body_lbl, text, item_delay, cps=64.0)

        def _render_table(self, spec: ExplainCardSpec, inner_width: int, base_delay: float) -> None:
            cols = len(spec.columns) or max((len(r) for r in spec.rows), default=1)
            table = QTableWidget(len(spec.rows), cols, self._body_container)
            table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setWordWrap(True)
            table.setFixedWidth(inner_width)

            if spec.columns:
                table.setHorizontalHeaderLabels([c.upper() for c in spec.columns[:cols]])
            else:
                table.horizontalHeader().hide()
            table.verticalHeader().hide()
            table.setShowGrid(False)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
            table.setItemDelegate(_RowDividerDelegate(table))
            table.setStyleSheet(
                f"QTableWidget {{ background: transparent; color: {_MONO_BODY}; border: none;"
                " font-family: 'Consolas', 'Segoe UI', sans-serif; font-size: 12px; }"
                f"QHeaderView::section {{ background: transparent; color: {_MONO_MUTED};"
                " border: none; border-bottom: 1px solid #7C7C8A; padding: 4px 6px;"
                " font-family: 'Consolas', monospace; font-size: 10px; font-weight: 700; }}"
            )

            header = table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            if cols >= 2:
                header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

            for r_idx, row in enumerate(spec.rows):
                for c_idx in range(cols):
                    val = row[c_idx] if c_idx < len(row) else ""
                    low = val.strip().lower()
                    if low == "yes":
                        item = QTableWidgetItem("✓")
                        item.setForeground(QColor(_MONO_PURE))
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    elif low == "no":
                        item = QTableWidgetItem("✕")
                        item.setForeground(QColor(_MONO_QUIET))
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    else:
                        item = QTableWidgetItem(val)
                        item.setForeground(QColor(_MONO_PURE if c_idx == 0 else _MONO_BODY))
                        if c_idx == 0:
                            item.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
                    table.setItem(r_idx, c_idx, item)

            table.resizeRowsToContents()
            head_h = table.horizontalHeader().height() if spec.columns else 0
            rows_h = sum(table.rowHeight(r) for r in range(table.rowCount()))
            table.setFixedHeight(head_h + rows_h + 6)
            self._body_layout.addWidget(table)
            self._register_reveal(table, base_delay + 0.06)

        def update_live_text(self, text: str) -> None:
            """Update the card's response text immediately without typewriter lag."""
            if self._summary_lbl is None:
                return
            self._typewriters = [tw for tw in self._typewriters if tw[0] is not self._summary_lbl]
            self._reveal_widgets = [rw for rw in self._reveal_widgets if rw[0] is not self._summary_lbl]
            eff = self._summary_lbl.graphicsEffect()
            if isinstance(eff, QGraphicsOpacityEffect):
                eff.setOpacity(1.0)
            self._summary_lbl.setText(text)
            self.adjustSize()
            if self._spec.duration_sec > 0:
                self._auto_hide_timer.start(int(self._spec.duration_sec * 1000))

        def start_open(self, pos: QPoint) -> None:
            """Show card at `pos` and trigger ASTRA corner-grow + staggered reveal."""
            self._closing = False
            self._anim_age = 0.0
            self._close_age = 0.0
            self.move(pos)
            self._chrome.set_anim_state(0.05, 0.0)
            self._header_opacity.setOpacity(0.0)
            for _, eff, _ in self._reveal_widgets:
                eff.setOpacity(0.0)

            self.show()
            self.raise_()
            self._anim_timer.start()

            self._auto_hide_timer.stop()
            if self._spec.duration_sec > 0:
                self._auto_hide_timer.start(int(self._spec.duration_sec * 1000))

        def animate_to(self, target_pos: QPoint) -> None:
            """Smoothly slide card to a new stacked position."""
            if self.pos() == target_pos:
                return
            if self._pos_anim is not None:
                self._pos_anim.stop()
            anim = QPropertyAnimation(self, b"pos", self)
            anim.setDuration(220)
            anim.setStartValue(self.pos())
            anim.setEndValue(target_pos)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.start()
            self._pos_anim = anim

        def start_close(self) -> None:
            """Fade out smoothly (ASTRA 0.28s close) and notify manager."""
            if self._closing:
                return
            self._auto_hide_timer.stop()
            self._closing = True
            self._close_age = 0.0
            if not self._anim_timer.isActive():
                self._anim_timer.start()

        def _tick_anim(self) -> None:
            dt = 0.016
            if self._closing:
                self._close_age += dt
                fade = max(0.0, 1.0 - self._close_age / 0.28)
                self._chrome.set_anim_state(1.0, fade)
                self._header_opacity.setOpacity(fade)
                for _, eff, _ in self._reveal_widgets:
                    eff.setOpacity(fade)
                if self._close_age >= 0.28:
                    self._anim_timer.stop()
                    self.hide()
                    self._on_closed(self)
                    self.deleteLater()
                return

            self._anim_age += dt
            u = min(1.0, self._anim_age / 0.30)
            e = 1.0 - (1.0 - u) ** 3
            fade = min(1.0, self._anim_age / 0.22)
            self._chrome.set_anim_state(e, fade)

            head_alpha = max(0.0, min(1.0, (self._anim_age - 0.18) / 0.18))
            self._header_opacity.setOpacity(head_alpha)

            all_done = u >= 1.0 and head_alpha >= 1.0
            for _, eff, delay in self._reveal_widgets:
                item_alpha = max(0.0, min(1.0, (self._anim_age - delay) / 0.20))
                eff.setOpacity(item_alpha)
                if item_alpha < 1.0:
                    all_done = False

            for lbl, full_text, delay, cps in self._typewriters:
                elapsed = max(0.0, self._anim_age - delay)
                chars = min(len(full_text), int(elapsed * cps))
                if len(lbl.text()) != chars:
                    lbl.setText(full_text[:chars])
                if chars < len(full_text):
                    all_done = False

            if all_done:
                self._anim_timer.stop()

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                event.accept()

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            self._drag_pos = None
            event.accept()

    class ExplainCardsOverlay(QObject):
        """Thread-safe multi-card manager docking ASTRA-style cards on screen."""

        show_card_requested = pyqtSignal(object)
        show_cards_requested = pyqtSignal(object, int)
        stream_response_requested = pyqtSignal(int, str, str)
        hide_requested = pyqtSignal()

        def __init__(self) -> None:
            super().__init__(None)
            self._cards: List[_ExplainCardWindow] = []
            self._pending_timers: List[QTimer] = []
            self._live_card: Optional[_ExplainCardWindow] = None
            self._live_turn_id: Optional[int] = None
            self.show_card_requested.connect(self._apply_card)
            self.show_cards_requested.connect(self._apply_cards_staggered)
            self.stream_response_requested.connect(self._apply_stream_response)
            self.hide_requested.connect(self._hide_all)

        def stream_response(self, turn_id: int, text: str, title: str = "response") -> None:
            """Thread-safe entrypoint to stream spoken text on screen instantaneously."""
            if QThread.currentThread() == self.thread():
                self._apply_stream_response(turn_id, text, title)
            else:
                self.stream_response_requested.emit(turn_id, text, title)

        def _apply_stream_response(self, turn_id: int, text: str, title: str) -> None:
            if self._live_card is not None and self._live_turn_id == turn_id and self._live_card in self._cards:
                self._live_card.update_live_text(text)
                self._reflow_positions(animate_all=False)
                return
            spec = ExplainCardSpec.from_args(
                kind="note",
                title=title or "response",
                summary=text,
                duration_sec=18.0,
                replace=True,
            )
            self._apply_card(spec)
            self._live_card = self._cards[-1] if self._cards else None
            self._live_turn_id = turn_id
            if self._live_card is not None:
                self._live_card.update_live_text(text)

        def active_count(self) -> int:
            return len(self._cards)

        def show_card(self, spec: ExplainCardSpec) -> None:
            """Thread-safe entrypoint to display an ExplainCardSpec."""
            if QThread.currentThread() == self.thread():
                self._apply_card(spec)
            else:
                self.show_card_requested.emit(spec)

        def show_cards(self, specs: List[ExplainCardSpec], stagger_ms: int = 2100) -> None:
            """Thread-safe entrypoint to reveal multiple cards one by one as SPIDY speaks."""
            if QThread.currentThread() == self.thread():
                self._apply_cards_staggered(specs, stagger_ms)
            else:
                self.show_cards_requested.emit(specs, stagger_ms)

        def hide_cards(self) -> None:
            """Thread-safe entrypoint to dismiss all visible cards."""
            if QThread.currentThread() == self.thread():
                self._hide_all()
            else:
                self.hide_requested.emit()

        def _cancel_pending(self) -> None:
            for t in self._pending_timers:
                t.stop()
                t.deleteLater()
            self._pending_timers.clear()

        def _hide_all(self) -> None:
            self._cancel_pending()
            for card in list(self._cards):
                card.start_close()

        def _on_card_closed(self, card: _ExplainCardWindow) -> None:
            if card is self._live_card:
                self._live_card = None
                self._live_turn_id = None
            if card in self._cards:
                self._cards.remove(card)
                self._reflow_positions(animate_all=True)

        def _apply_cards_staggered(self, specs: List[ExplainCardSpec], stagger_ms: int) -> None:
            self._cancel_pending()
            if not specs:
                return
            self._apply_card(specs[0])
            for idx, spec in enumerate(specs[1:], start=1):
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(lambda s=spec, tm=timer: self._on_stagger_fire(s, tm))
                self._pending_timers.append(timer)
                timer.start(idx * max(400, stagger_ms))

        def _on_stagger_fire(self, spec: ExplainCardSpec, timer: QTimer) -> None:
            if timer in self._pending_timers:
                self._pending_timers.remove(timer)
            timer.deleteLater()
            self._apply_card(spec)

        def _apply_card(self, spec: ExplainCardSpec) -> None:
            if spec.replace and self._cards:
                for old in list(self._cards):
                    old.start_close()

            while len(self._cards) >= MAX_VISIBLE_CARDS:
                evict = next((c for c in self._cards if not c.is_pinned), self._cards[0])
                self._cards.remove(evict)
                evict.start_close()

            card = _ExplainCardWindow(spec, on_closed=self._on_card_closed)
            self._cards.append(card)
            positions = self._compute_positions()
            for existing, pos in zip(self._cards[:-1], positions[:-1]):
                existing.animate_to(pos)
            card.start_open(positions[-1])

        def _compute_positions(self) -> List[QPoint]:
            screen = QApplication.primaryScreen()
            if screen is None:
                return [QPoint(40, 90 + i * 24) for i in range(len(self._cards))]
            geom = screen.availableGeometry()
            gap = 12
            col_right = geom.right() - 24
            y = geom.top() + 86
            col_max_w = 0
            positions: List[QPoint] = []
            for card in self._cards:
                w = card.width()
                h = max(120, card.height())
                if y + h > geom.bottom() - 16 and y > geom.top() + 86:
                    col_right = max(geom.left() + 16 + w, col_right - col_max_w - gap)
                    y = geom.top() + 86
                    col_max_w = 0
                col_max_w = max(col_max_w, w)
                positions.append(QPoint(max(geom.left() + 12, col_right - w), y))
                y += h + gap
            return positions

        def _reflow_positions(self, animate_all: bool = True) -> None:
            positions = self._compute_positions()
            for card, pos in zip(self._cards, positions):
                if animate_all:
                    card.animate_to(pos)
                else:
                    card.move(pos)


_overlay_instance: Optional["ExplainCardsOverlay"] = None


def get_explain_cards_overlay() -> Optional["ExplainCardsOverlay"]:
    """Return the singleton ExplainCardsOverlay when Qt GUI thread is ready, else None."""
    global _overlay_instance
    if not _PYQT_AVAILABLE:
        return None
    if _overlay_instance is not None:
        return _overlay_instance
    app = QApplication.instance()
    if app is None:
        return None
    if QThread.currentThread() != app.thread():
        return None
    _overlay_instance = ExplainCardsOverlay()
    return _overlay_instance
