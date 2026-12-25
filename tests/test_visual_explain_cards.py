"""Unit tests for ASTRA-style visual explanation cards (`ui_cards` + `visual_explain`)."""

from __future__ import annotations

import pytest

from actions import visual_explain as visual_explain_mod
from core.action_loader import _validate
from core.visual_explain_companion import (
    VisualExplainCompanion,
    build_cards_for_topic,
    is_sparse_spec,
    should_auto_explain,
)
from ui_cards import ExplainCardSpec, format_math_tex, format_number, get_explain_cards_overlay


class _FakeOverlay:
    def __init__(self) -> None:
        self.shown: list[ExplainCardSpec] = []
        self.hidden_count = 0

    def show_card(self, spec: ExplainCardSpec) -> None:
        self.shown.append(spec)

    def show_cards(self, specs: list[ExplainCardSpec], stagger_ms: int = 2100) -> None:
        self.shown.extend(specs)

    def hide_cards(self) -> None:
        self.hidden_count += 1


def test_visual_explain_tool_passes_action_loader_validation() -> None:
    record = _validate(visual_explain_mod, "visual_explain.py")
    assert record.valid is True, record.error
    assert record.name == "visual_explain"
    assert record.behavior is None
    assert record.scheduling is None

    # Also verify action_loader's parameters=dict dispatch contract (non-sparse, deterministic)
    res = visual_explain_mod.visual_explain(
        parameters={
            "kind": "card",
            "title": "via parameters",
            "summary": "Works via ActionRegistry",
            "items": ["Validated schema", "Dispatched parameters"],
        }
    )
    assert "via parameters" in res


def test_get_explain_cards_overlay_returns_none_when_headless() -> None:
    assert get_explain_cards_overlay() is None


def test_explain_card_spec_normalizes_kinds_and_bounds() -> None:
    spec = ExplainCardSpec.from_args(
        kind="TABLE",
        title="  HTTP vs WebSocket  ",
        summary="Key differences",
        columns=["Protocol", "Direction"],
        rows=[["HTTP", "Request/Response"], ["WebSocket", "Full Duplex"]],
        duration_sec=999,
    )
    assert spec.kind == "table"
    assert spec.title == "HTTP vs WebSocket"
    assert spec.duration_sec == 120.0
    assert len(spec.rows) == 2

    fallback = ExplainCardSpec.from_args(kind="unknown_kind", title="", duration_sec=-5)
    assert fallback.kind == "card"
    assert fallback.title == "explanation"
    assert fallback.duration_sec == 0.0


@pytest.mark.parametrize("kind", ["card", "list", "note", "flow"])
def test_visual_explain_displays_supported_card_kinds(kind: str) -> None:
    fake = _FakeOverlay()
    res = visual_explain_mod.visual_explain(
        kind=kind,
        title=f"test {kind}",
        summary="Concise explanation",
        items=["Step A", "Step B"],
        sources=["SPIDY"],
        overlay=fake,
    )
    assert f"[test {kind} | {kind}]" in res
    assert len(fake.shown) == 1
    assert fake.shown[0].kind == kind
    assert fake.shown[0].items == ["Step A", "Step B"]


def test_visual_explain_hide_and_empty_guard() -> None:
    fake = _FakeOverlay()
    empty_res = visual_explain_mod.visual_explain(kind="card", title="empty", overlay=fake)
    assert empty_res.startswith("Skipped visual_explain")
    assert len(fake.shown) == 0

    hide_res = visual_explain_mod.visual_explain(kind="hide", title="hide", overlay=fake)
    assert hide_res == "Visual explanation cards hidden."
    assert fake.hidden_count == 1


def test_visual_explain_multi_card_stack_defaults_to_non_replacing() -> None:
    fake = _FakeOverlay()
    visual_explain_mod.visual_explain(
        kind="card",
        title="overview",
        summary="First card",
        overlay=fake,
    )
    visual_explain_mod.visual_explain(
        kind="flow",
        title="pipeline",
        items=["Input", "Process", "Output"],
        overlay=fake,
    )
    assert len(fake.shown) == 2
    assert fake.shown[0].replace is False
    assert fake.shown[1].replace is False
    assert fake.shown[1].kind == "flow"

    visual_explain_mod.visual_explain(
        kind="table",
        title="replaced",
        columns=["A", "B"],
        rows=[["1", "2"]],
        replace=True,
        overlay=fake,
    )
    assert fake.shown[2].replace is True


def test_visual_explain_batch_cards_and_flow_graph_spec() -> None:
    fake = _FakeOverlay()
    res = visual_explain_mod.visual_explain(
        parameters={
            "kind": "card",
            "title": "black hole deck",
            "cards": [
                {
                    "kind": "card",
                    "title": "black holes",
                    "heading": "Black Hole Theory",
                    "summary": "Region where gravity prevents light from escaping.",
                    "items": ["Event horizon", "Singularity"],
                    "tone": "cyan",
                },
                {
                    "kind": "flow",
                    "title": "star collapse",
                    "nodes": [
                        {"id": "a", "label": "Massive Star", "shape": "round", "tone": "cyan"},
                        {"id": "b", "label": "Core > TOV?", "shape": "diamond", "tone": "amber"},
                        {"id": "c", "label": "Black Hole", "shape": "round", "tone": "lime"},
                    ],
                    "links": [
                        {"from": "a", "to": "b", "label": "fuel ends"},
                        {"from": "b", "to": "c", "label": "yes"},
                    ],
                },
                {
                    "kind": "table",
                    "title": "types",
                    "columns": ["Type", "Mass", "Hawking Rad"],
                    "rows": [["Stellar", "5-20 M", "no"], ["Primordial", "Tiny", "yes"]],
                },
            ],
        },
        overlay=fake,
    )
    assert "Visual cards (3) are opening one by one" in res
    assert len(fake.shown) == 3
    flow_spec = fake.shown[1]
    assert flow_spec.kind == "flow"
    assert [n.shape for n in flow_spec.nodes] == ["round", "diamond", "round"]
    assert flow_spec.links[0].label == "fuel ends"


def test_visual_explain_astra_beats_syncs_say_and_marks() -> None:
    fake = _FakeOverlay()
    res = visual_explain_mod.visual_explain(
        parameters={
            "title": "dns resolution",
            "beats": [
                {
                    "say": "First, your browser asks a DNS resolver for the website's IP address.",
                    "marks": [
                        {
                            "kind": "card",
                            "title": "dns overview",
                            "heading": "The Internet Phonebook",
                            "summary": "Maps domain names to IP addresses.",
                        }
                    ],
                },
                {
                    "say": "Then the query flows from root to TLD to the authoritative nameserver.",
                    "marks": [
                        {
                            "kind": "flow",
                            "title": "dns lookup",
                            "nodes": [{"id": "a", "label": "Browser"}, {"id": "b", "label": "Resolver"}],
                            "links": [{"from": "a", "to": "b"}],
                        }
                    ],
                },
            ],
        },
        overlay=fake,
    )
    assert len(fake.shown) == 2
    assert "Visual cards (2) are opening one by one" in res
    assert "1. First, your browser asks a DNS resolver" in res
    assert "2. Then the query flows from root" in res


def test_companion_intent_detection_and_sparse_enrichment() -> None:
    assert should_auto_explain("Explain black hole theory") is True
    assert should_auto_explain("How does DNS work?") is True
    assert should_auto_explain("Compare TCP vs UDP") is True
    assert should_auto_explain("Open Google Chrome") is False
    assert should_auto_explain("Play some music") is False
    assert should_auto_explain("What is the time right now?") is False
    assert should_auto_explain("What's the weather in Mumbai?") is False
    assert should_auto_explain("Who are you?") is False
    assert should_auto_explain("What is the capital of France?") is False

    sparse = ExplainCardSpec.from_args(kind="card", title="dns", summary="DNS maps names.")
    rich = ExplainCardSpec.from_args(kind="card", title="dns", summary="DNS resolves domains.", items=["Root", "TLD"])
    assert is_sparse_spec(sparse) is True
    assert is_sparse_spec(rich) is False

    built = build_cards_for_topic(
        "Explain DNS",
        "DNS translates hostnames to IPs.",
        json_fn=lambda _p: {
            "cards": [
                {"kind": "card", "title": "dns", "heading": "DNS", "summary": "Phonebook of the internet.", "items": ["Maps domains to IPs", "Hierarchical cache"]},
                {"kind": "flow", "title": "lookup", "nodes": [{"id": "a", "label": "Browser"}, {"id": "b", "label": "Resolver"}], "links": [{"from": "a", "to": "b"}]},
            ]
        },
    )
    assert len(built) == 2

    fake = _FakeOverlay()
    res = visual_explain_mod.visual_explain(
        parameters={"kind": "card", "title": "DNS Resolution", "summary": "DNS translates domain names."},
        overlay=fake,
        card_builder=lambda topic, ctx: built,
    )
    assert len(fake.shown) == 2
    assert "Visual cards (2) are opening one by one" in res


def test_companion_trigger_deduplicates_and_respects_explicit_tool() -> None:
    fake = _FakeOverlay()
    calls = 0

    def _builder(user_q: str, spoken: str) -> list[ExplainCardSpec]:
        nonlocal calls
        calls += 1
        return [ExplainCardSpec.from_args(kind="card", title="auto", summary="Auto card", items=["Point 1", "Point 2"])]

    comp = VisualExplainCompanion(overlay_provider=lambda: fake, card_builder=_builder)
    comp._run_turn(1, "Explain recursion", "Recursion is...")
    assert len(fake.shown) == 1
    assert calls == 1

    # Explicit tool call marks turn superseded so auto-companion won't run
    comp.mark_explicit_tool_call(2)
    assert comp.maybe_trigger_async(2, "Explain recursion", "...") is False


def test_math_and_bars_formatting_and_visual_explain() -> None:
    assert format_math_tex(r"\frac{-b \pm \sqrt{b^2 - 4ac}}{2a}") == "(-b ± √(b² - 4ac))/(2a)"
    assert format_math_tex(r"E = mc^{2} + x_{1}") == "E = mc² + x₁"
    assert format_number(1_500_000) == "1.5M"
    assert format_number(1250) == "1,250"
    assert should_auto_explain("Solve x^2 - 5x + 6 = 0") is True
    assert should_auto_explain("Derive the area formula of a circle") is True

    fake = _FakeOverlay()
    res = visual_explain_mod.visual_explain(
        parameters={
            "title": "quadratic equation",
            "cards": [
                {
                    "kind": "math",
                    "title": "quadratic formula",
                    "heading": "Solving ax² + bx + c = 0",
                    "steps": [
                        {"tex": r"x = \frac{-b \pm \sqrt{b^{2} - 4ac}}{2a}", "note": "Standard quadratic formula"},
                        {"tex": r"\Delta = b^{2} - 4ac", "note": "Discriminant determines root count"},
                    ],
                },
                {
                    "kind": "bars",
                    "title": "planet gravity",
                    "unit": "m/s^2",
                    "bars": [{"label": "Earth", "value": 9.81}, {"label": "Jupiter", "value": 24.79}],
                },
            ],
        },
        overlay=fake,
    )
    assert len(fake.shown) == 2
    assert fake.shown[0].kind == "math"
    assert len(fake.shown[0].steps) == 2
    assert fake.shown[1].kind == "bars"
    assert fake.shown[1].unit == "m/s^2"
    assert "Visual cards (2) are opening one by one" in res


def test_show_response_if_unhandled_and_voice_output_default(tmp_path, monkeypatch) -> None:
    fake = _FakeOverlay()
    comp = VisualExplainCompanion(overlay_provider=lambda: fake)

    # Unhandled turn displays spoken response on screen as a note card
    shown = comp.show_response_if_unhandled(10, "It is 6:25 PM.", title="s.p.i.d.y.")
    assert shown is True
    assert len(fake.shown) == 1
    assert fake.shown[0].kind == "note"
    assert fake.shown[0].summary == "It is 6:25 PM."
    assert fake.shown[0].replace is True

    # Already-shown turn does not duplicate
    assert comp.show_response_if_unhandled(10, "It is 6:25 PM.") is False

    # Turn handled by explicit visual_explain is skipped
    comp.mark_explicit_tool_call(11)
    assert comp.show_response_if_unhandled(11, "Cards are on screen.") is False

    # Voice output defaults to False (restricted from playing)
    import memory.config_manager as cfg
    monkeypatch.setattr(cfg, "load_api_keys", lambda: {})
    assert cfg.get_voice_output_enabled() is False
