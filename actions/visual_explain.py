"""Auto-discovered visual explanation card action for S.P.I.D.Y. AI.

Supports:
- ASTRA `beats=[{say, marks}]` mode
- Flat `cards=[...]` deck mode
- Single-card mode (automatically enriched via `build_cards_for_topic` when sparse)
Returns the synced narration/points cleanly so Gemini Live teaches the full topic
out loud instead of stopping at a 1-sentence confirmation.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from core.visual_explain_companion import build_cards_for_topic, is_sparse_spec
from ui_cards import ExplainCardSpec, get_explain_cards_overlay


def _build_spec_from_dict(raw: dict[str, Any], default_replace: bool = False) -> ExplainCardSpec:
    return ExplainCardSpec.from_args(
        kind=raw.get("kind", "card"),
        title=raw.get("title", "explanation"),
        heading=raw.get("heading", ""),
        summary=raw.get("summary", ""),
        items=raw.get("items") or [],
        columns=raw.get("columns") or [],
        rows=raw.get("rows") or [],
        nodes=raw.get("nodes") or [],
        links=raw.get("links") or [],
        shapes=raw.get("shapes") or [],
        steps=raw.get("steps") or [],
        bars=raw.get("bars") or [],
        unit=raw.get("unit", ""),
        direction=raw.get("direction", "down"),
        sources=raw.get("sources") or [],
        tone=raw.get("tone", "neutral"),
        duration_sec=raw.get("duration_sec", 34.0),
        replace=raw.get("replace", default_replace),
    )


def _has_card_content(spec: ExplainCardSpec) -> bool:
    return bool(spec.summary or spec.items or spec.rows or spec.nodes or spec.shapes or spec.steps or spec.bars)


def _format_sync_digest(specs: list[ExplainCardSpec], beat_says: Optional[list[str]] = None) -> str:
    """Return exact beat narration + instruction so voice teaches thoroughly in sync."""
    if beat_says and any(s.strip() for s in beat_says):
        lines = [
            f"Visual cards ({len(specs)}) are opening one by one. "
            "Now speak a thorough, multi-sentence explanation teaching these beats clearly in order "
            "(NEVER say 'I have shown you cards' or stop after 1 sentence):"
        ]
        for idx, line in enumerate(beat_says, start=1):
            if line.strip():
                lines.append(f"{idx}. {line.strip()}")
        return "\n".join(lines)

    lines = [
        f"Visual cards ({len(specs)}) are opening one by one. "
        "Now explain the full topic thoroughly out loud in 4-6+ clear sentences covering "
        "the core concept, how it works, and examples (NEVER just say 'I showed you cards'):"
    ]
    for idx, sp in enumerate(specs, start=1):
        parts: list[str] = []
        if sp.heading:
            parts.append(sp.heading)
        if sp.summary:
            parts.append(sp.summary)
        if sp.items:
            parts.append("; ".join(sp.items[:4]))
        if sp.nodes:
            parts.append(" -> ".join(n.label for n in sp.nodes[:6]))
        if sp.rows:
            parts.append("; ".join(" | ".join(r) for r in sp.rows[:4]))
        if sp.steps:
            parts.append("; ".join(st.tex for st in sp.steps[:4]))
        if sp.bars:
            parts.append("; ".join(f"{b.label}: {b.value}" for b in sp.bars[:4]))
        lines.append(f"{idx}. [{sp.title} | {sp.kind}] {' — '.join(parts)}")
    return "\n".join(lines)


def _dispatch_cards(target_overlay: Any, specs: list[ExplainCardSpec]) -> None:
    if target_overlay is None or not specs:
        return
    if len(specs) > 1 and hasattr(target_overlay, "show_cards"):
        target_overlay.show_cards(specs)
    else:
        for spec in specs:
            target_overlay.show_card(spec)


def visual_explain(
    parameters: Optional[dict[str, Any]] = None,
    *,
    kind: str = "card",
    title: str = "explanation",
    topic: str = "",
    heading: str = "",
    summary: str = "",
    items: Optional[list[str]] = None,
    columns: Optional[list[str]] = None,
    rows: Optional[list[list[str]]] = None,
    nodes: Optional[list[dict[str, Any]]] = None,
    links: Optional[list[dict[str, Any]]] = None,
    shapes: Optional[list[dict[str, Any]]] = None,
    steps: Optional[list[dict[str, Any]]] = None,
    bars: Optional[list[dict[str, Any]]] = None,
    unit: str = "",
    direction: str = "down",
    sources: Optional[list[str]] = None,
    tone: str = "neutral",
    duration_sec: float = 34.0,
    replace: bool = False,
    beats: Optional[list[dict[str, Any]]] = None,
    cards: Optional[list[dict[str, Any]]] = None,
    overlay: Any = None,
    overlay_provider: Callable[[], Any] = get_explain_cards_overlay,
    card_builder: Optional[Callable[..., list[ExplainCardSpec]]] = None,
    **_: Any,
) -> str:
    """Show or hide ASTRA-style visual explanation cards on screen."""
    params = dict(parameters or {})
    if params:
        kind = params.get("kind", kind)
        title = params.get("title", title)
        topic = params.get("topic", topic)
        heading = params.get("heading", heading)
        summary = params.get("summary", summary)
        items = params.get("items", items)
        columns = params.get("columns", columns)
        rows = params.get("rows", rows)
        nodes = params.get("nodes", nodes)
        links = params.get("links", links)
        shapes = params.get("shapes", shapes)
        steps = params.get("steps", steps)
        bars = params.get("bars", bars)
        unit = params.get("unit", unit)
        direction = params.get("direction", direction)
        sources = params.get("sources", sources)
        tone = params.get("tone", tone)
        duration_sec = params.get("duration_sec", duration_sec)
        replace = params.get("replace", replace)
        beats = params.get("beats", beats)
        cards = params.get("cards", cards)

    target_overlay = overlay if overlay is not None else overlay_provider()

    normalized_kind = str(kind or "card").strip().lower()
    if normalized_kind == "hide":
        if target_overlay is not None:
            target_overlay.hide_cards()
        return "Visual explanation cards hidden."

    # ASTRA-style beats=[{say, marks}] mode (1-to-1 synced speech + visual cards)
    if isinstance(beats, list) and beats:
        specs: list[ExplainCardSpec] = []
        beat_says: list[str] = []
        for b_idx, beat in enumerate(beats[:4]):
            if not isinstance(beat, dict):
                continue
            say_txt = str(beat.get("say") or "").strip()
            if say_txt:
                beat_says.append(say_txt)
            raw_marks = beat.get("marks") or []
            if isinstance(raw_marks, dict):
                raw_marks = [raw_marks]
            for m_idx, raw_mark in enumerate(raw_marks):
                if not isinstance(raw_mark, dict):
                    continue
                if len(specs) >= 4:
                    break
                spec = _build_spec_from_dict(
                    raw_mark,
                    default_replace=(replace and b_idx == 0 and m_idx == 0),
                )
                if _has_card_content(spec):
                    specs.append(spec)
        if not specs:
            return "Skipped visual_explain: beats contained no valid marks."
        _dispatch_cards(target_overlay, specs)
        return _format_sync_digest(specs, beat_says)

    # Multi-card deck mode
    if isinstance(cards, list) and cards:
        specs = []
        for idx, raw_card in enumerate(cards[:4]):
            if not isinstance(raw_card, dict):
                continue
            spec = _build_spec_from_dict(raw_card, default_replace=(replace and idx == 0))
            if _has_card_content(spec):
                specs.append(spec)
        if not specs:
            return "Skipped visual_explain: cards list contained no valid content."
        _dispatch_cards(target_overlay, specs)
        return _format_sync_digest(specs)

    spec = ExplainCardSpec.from_args(
        kind=normalized_kind,
        title=title or topic or "explanation",
        heading=heading,
        summary=summary,
        items=items or [],
        columns=columns or [],
        rows=rows or [],
        nodes=nodes or [],
        links=links or [],
        shapes=shapes or [],
        steps=steps or [],
        bars=bars or [],
        unit=unit,
        direction=direction,
        sources=sources or [],
        tone=tone,
        duration_sec=duration_sec,
        replace=replace,
    )

    # Auto-enrich sparse calls (when summary/content exists) or explicit topic-only calls
    should_enrich = bool(topic.strip()) or (_has_card_content(spec) and is_sparse_spec(spec))
    if should_enrich:
        query_topic = (topic or heading or title or "").strip()
        if query_topic and query_topic.lower() not in ("explanation", "empty"):
            builder = card_builder or build_cards_for_topic
            enriched = builder(query_topic, summary or "")
            if enriched:
                _dispatch_cards(target_overlay, enriched)
                return _format_sync_digest(enriched)

    if not _has_card_content(spec):
        return "Skipped visual_explain: provide topic, beats, cards, summary, items, rows, nodes, or shapes."

    _dispatch_cards(target_overlay, [spec])
    return _format_sync_digest([spec])


TOOL = {
    "name": "visual_explain",
    "description": (
        "Display floating ASTRA-style visual explanation cards while teaching. "
        "Pass `topic` (or ASTRA `beats=[{say, marks}]`, as many cards/beats as fit the topic) "
        "so cards open one by one on screen. Always deliver a complete spoken explanation aloud "
        "afterward — never just say you showed cards. Use kind='hide' to dismiss cards."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "title": {
                "type": "STRING",
                "description": "Short lowercase topic title (2-5 words).",
            },
            "topic": {
                "type": "STRING",
                "description": "Topic/question to auto-build a rich multi-card deck if not supplying full beats.",
            },
            "beats": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "say": {"type": "STRING"},
                        "marks": {"type": "ARRAY", "items": {"type": "OBJECT"}},
                    },
                },
                "description": "ASTRA-style list of beats (1-4): each {say: 'spoken explanation', marks: [{kind, title, ...}]}.",
            },
            "kind": {
                "type": "STRING",
                "description": "Single-card layout: 'math', 'bars', 'flow', 'draw', 'table', 'list', 'card', 'note', or 'hide'.",
            },
            "heading": {
                "type": "STRING",
                "description": "Optional bold headline inside the card.",
            },
            "summary": {
                "type": "STRING",
                "description": "1-2 crisp sentences explaining the core idea.",
            },
            "items": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Bullet points, numbered items, or fallback flow steps.",
            },
            "columns": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Column headers when kind='table'.",
            },
            "rows": {
                "type": "ARRAY",
                "items": {"type": "ARRAY", "items": {"type": "STRING"}},
                "description": "Table rows when kind='table' ('yes'/'no' render as ✓/✕).",
            },
            "nodes": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "id": {"type": "STRING"},
                        "label": {"type": "STRING"},
                        "shape": {"type": "STRING"},
                        "tone": {"type": "STRING"},
                    },
                },
                "description": "Flowchart nodes for kind='flow'.",
            },
            "links": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "from": {"type": "STRING"},
                        "to": {"type": "STRING"},
                        "label": {"type": "STRING"},
                        "flow": {"type": "BOOLEAN"},
                    },
                },
                "description": "Directed edges between node ids for kind='flow'.",
            },
            "shapes": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "type": {"type": "STRING"},
                        "x": {"type": "NUMBER"},
                        "y": {"type": "NUMBER"},
                        "x2": {"type": "NUMBER"},
                        "y2": {"type": "NUMBER"},
                        "r": {"type": "NUMBER"},
                        "w": {"type": "NUMBER"},
                        "h": {"type": "NUMBER"},
                        "label": {"type": "STRING"},
                        "dashed": {"type": "BOOLEAN"},
                    },
                },
                "description": "Progressive sketch primitives for kind='draw' (0..1000 coords).",
            },
            "steps": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "tex": {"type": "STRING"},
                        "note": {"type": "STRING"},
                    },
                },
                "description": "Worked math equation steps for kind='math' ({tex, note}).",
            },
            "bars": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "label": {"type": "STRING"},
                        "value": {"type": "NUMBER"},
                    },
                },
                "description": "Numeric comparison bars for kind='bars' ({label, value}).",
            },
            "unit": {
                "type": "STRING",
                "description": "Optional unit label for kind='bars' (e.g. 'ms', '%', 'km/s').",
            },
            "sources": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Optional short source labels.",
            },
            "duration_sec": {
                "type": "NUMBER",
                "description": "Auto-hide timeout in seconds (default 34, 0 to keep until closed).",
            },
            "replace": {
                "type": "BOOLEAN",
                "description": "If true, closes previous cards first. Keep false (default) so cards stack.",
            },
            "cards": {
                "type": "ARRAY",
                "items": {"type": "OBJECT"},
                "description": "Alternative flat list of 1-4 card objects.",
            },
        },
        "required": ["title"],
    },
    "handler": visual_explain,
}
