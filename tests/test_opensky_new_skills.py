"""
Tests for all newly added Opensky skills:
  - Expanded LocalRouter (browser, text, smart/i18n scroll, polite prefixes, screen tools)
  - Conditional workflow steps (wait for, expect)
  - Screen annotations & copy_region
  - Risk-gated visual review & anti-shift check
  - Headless CLI & desktop_hands TOOL validation
"""
from __future__ import annotations

from types import SimpleNamespace

from PIL import Image, ImageDraw

from actions.desktop_hands import TOOL
from core.action_loader import _validate
from core.gui_grounding import GroundingResult
from core.opensky_hands.local_router import LocalRouter
from core.opensky_hands.resolver import ResolvedTarget
from core.opensky_hands.review import (
    classify_action_risk,
    needs_review,
    request_visual_review,
)
from core.opensky_hands.screen_tools import (
    copy_screen_region_to_clipboard,
    show_screen_box,
    show_screen_label,
)
from core.opensky_hands.workflows import WorkflowStore, bind_workflow, compile_workflow
from scripts.spidy_cli import run_cli
from ui_annotations import get_annotations_overlay
from ui_review import get_review_sheet


def test_expanded_local_router_browser_text_scroll_i18n_and_screen(tmp_path):
    events = []

    class _NoNumbers:
        active = False

    class _NoResolver:
        def resolve(self, *a, **kw):
            return ResolvedTarget(grounding=GroundingResult(found=False), source="none")

    router = LocalRouter(
        numbered_manager=_NoNumbers(),
        workflow_store=WorkflowStore(storage_path=tmp_path / "wf.json"),
        resolver=_NoResolver(),
        open_fn=lambda name: f"Opened {name}.",
        scroll_fn=lambda dy: events.append(("scroll", dy)),
        press_fn=lambda sc: events.append(("press", sc)),
        type_fn=lambda txt: events.append(("type", txt)),
        label_fn=lambda txt: f"Labeled:{txt}",
        copy_region_fn=lambda: "Copied!",
        record_fn=lambda s: f"Recorded:{s}s",
    )

    # Browser & text shortcuts
    assert router.try_handle("new tab").message == "Opened a new tab."
    assert router.try_handle("switch to tab 3").message == "Switched to tab 3."
    assert router.try_handle("zoom in").message == "Zoomed in."
    assert router.try_handle("select all").message == "Selected all."
    assert router.try_handle("bold the selection").message == "Toggled bold."
    assert router.try_handle("type Hello, World!").message == "Typed 13 character(s)."

    # Smart scroll + relative follow-up + i18n
    assert router.try_handle("scroll down 400").message == "Scrolled down 400."
    assert router.try_handle("a little more").message == "Scrolled down a little more."
    assert router.try_handle("向上滚动").message == "Scrolled up."
    assert router.try_handle("desplázate hacia abajo").message == "Scrolled down."
    assert router.try_handle("नीचे स्क्रॉल करें").message == "Scrolled down."

    # Polite prefix + expanded app
    assert router.try_handle("Hey Spidy, could you please open chrome?").message == "Opened chrome."

    # Screen tools
    assert router.try_handle("label Hello").message == "Labeled:Hello"
    assert router.try_handle("copy region").message == "Copied!"
    assert router.try_handle("record screen for 7 seconds").message == "Recorded:7s"

    assert ("press", "ctrl+t") in events
    assert ("press", "ctrl+3") in events
    assert ("press", "ctrl+a") in events
    assert ("type", "Hello, World!") in events
    assert ("scroll", -400) in events
    assert ("scroll", -200) in events
    assert ("scroll", 600) in events


def test_conditional_workflow_wait_for_and_expect():
    compiled = compile_workflow([
        "wait for {{section}}",
        "click {{section}}",
        "expect {{heading}}",
    ])
    assert compiled.fields == ["section", "heading"]

    bound = bind_workflow(compiled, '{"section": "Reports", "heading": "Overview"}')
    assert [s.action for s in bound] == ["wait_for", "click", "expect"]
    assert bound[0].text == "Reports"
    assert bound[2].text == "Overview"


def test_screen_tools_label_box_and_copy_region():
    shown = []

    class _StubOverlay:
        def show_annotation(self, spec, bounds):
            shown.append((spec.kind, spec.text, spec.x, spec.y))

    assert "Hello" in show_screen_label("Hello", overlay=_StubOverlay())
    assert "Displayed box" in show_screen_box(100, 100, 200, 150, text="Target", overlay=_StubOverlay())
    assert shown == [("label", "Hello", 500, 140), ("box", "Target", 100, 100)]

    copied = []
    msg = copy_screen_region_to_clipboard(
        region_capturer=lambda x, y, w, h: Image.new("RGB", (320, 180), "blue"),
        clipboard_writer=lambda img: copied.append(img.size),
    )
    assert "320x180" in msg
    assert copied == [(320, 180)]


def test_review_risk_classification_and_anti_shift_check():
    assert classify_action_risk("scroll") == "safe"
    assert classify_action_risk("click") == "sensitive"
    assert classify_action_risk("click", "Delete file") == "high"

    assert needs_review("click", "Save", policy="never") is False
    assert needs_review("click", "Save", policy="high_only") is False
    assert needs_review("click", "Delete", policy="high_only") is True
    assert needs_review("click", "Save", policy="sensitive") is True

    img1 = Image.new("RGB", (240, 108), "white")
    img2 = Image.new("RGB", (240, 108), "white")
    ImageDraw.Draw(img2).rectangle([10, 10, 80, 80], fill="red")

    class _AllowUI:
        def __init__(self, allow=True):
            self.allow = allow

        def ask(self, title, detail, png_bytes=b""):
            return self.allow

    # Approved & unchanged -> allowed
    ok, _ = request_visual_review(
        "click", "Save", before_patch=img1, patch_recapturer=lambda: img1,
        policy="sensitive", review_ui=_AllowUI(True),
    )
    assert ok is True

    # User declined -> cancelled
    ok, reason = request_visual_review(
        "click", "Save", before_patch=img1, patch_recapturer=lambda: img1,
        policy="sensitive", review_ui=_AllowUI(False),
    )
    assert ok is False and "Cancelled" in reason

    # Target shifted during approval -> aborted
    ok, reason = request_visual_review(
        "click", "Save", before_patch=img1, patch_recapturer=lambda: img2,
        policy="sensitive", review_ui=_AllowUI(True),
    )
    assert ok is False and "target moved" in reason


def test_headless_overlays_tool_and_cli():
    assert get_annotations_overlay() is None
    assert get_review_sheet() is None
    rec = _validate(SimpleNamespace(TOOL=TOOL), "desktop_hands.py")
    assert rec.valid is True, rec.error
    assert run_cli(["list", "workflows"]) == 0
    assert run_cli(["unknown", "complex", "request"]) == 2
