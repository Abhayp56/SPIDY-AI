"""
Tests for Phase 2: Local OCR, HybridTargetResolver, and gui_navigator integration.
"""
from __future__ import annotations

import json
from typing import List

from actions.gui_navigator import gui_navigator
from core.gui_grounding import GroundingResult
from core.opensky_hands.ocr import LocalOCREngine, OCRLine, OCRWord, match_ocr_label
from core.opensky_hands.privacy import ScreenBounds
from core.opensky_hands.resolver import HybridTargetResolver
from core.opensky_hands.uia_bridge import UIABridge

_WIN_TOKEN = "a" * 64
_CTRL_TOKEN = "b" * 64


class _FakeStream:
    def __init__(self, lines: List[str] | None = None):
        self._lines = list(lines or [])
        self.written: List[str] = []

    def write(self, data: str) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _FakeProcess:
    def __init__(self, lines: List[str]):
        self.stdin = _FakeStream()
        self.stdout = _FakeStream(lines)
        self.killed = False

    def poll(self):
        return None

    def kill(self) -> None:
        self.killed = True


class _StubVLM:
    def __init__(self, result: GroundingResult):
        self.result = result
        self.calls: List[tuple] = []

    def find_element(self, description: str, window_query=None) -> GroundingResult:
        self.calls.append((description, window_query))
        return self.result


def test_match_ocr_label_unambiguous_and_suffix_stripping():
    lines = [
        OCRLine(
            text="Copy link",
            words=[
                OCRWord("Copy", 100, 100, 160, 130),
                OCRWord("link", 165, 100, 220, 130),
            ],
        ),
        OCRLine(
            text="Cancel",
            words=[OCRWord("Cancel", 500, 800, 600, 840)],
        ),
        OCRLine(
            text="Cancel",
            words=[OCRWord("Cancel", 700, 800, 800, 840)],
        ),
    ]
    # Single match with "the ... button" suffix stripped
    pt = match_ocr_label(lines, "the Copy link button", width=1000, height=1000)
    assert pt == (160, 115)

    # Ambiguous duplicate "Cancel" must return None
    assert match_ocr_label(lines, "Cancel", width=1000, height=1000) is None

    # Too short (<2 chars) must return None
    assert match_ocr_label(lines, "X", width=1000, height=1000) is None


def test_local_ocr_engine_worker_protocol():
    ocr_reply = json.dumps({
        "id": 1,
        "lines": [
            {
                "text": "Settings",
                "words": [{"text": "Settings", "left": 200, "top": 100, "right": 300, "bottom": 140}],
            }
        ],
    }) + "\n"
    proc = _FakeProcess(['"ready"\n', ocr_reply])
    engine = LocalOCREngine(process_factory=lambda: proc, is_windows=True)
    lines = engine.recognize_png_bytes(b"\x89PNG\r\n\x1a\nfake")
    assert len(lines) == 1
    assert lines[0].text == "Settings"
    assert lines[0].words[0].left == 200
    engine.dispose()
    assert proc.killed is True


def test_hybrid_resolver_prefers_uia_over_ocr_and_vlm():
    ctrl = {
        "id": _CTRL_TOKEN,
        "role": "button",
        "name": "Reload",
        "x": 100,
        "y": 40,
        "width": 60,
        "height": 30,
    }
    uia_proc = _FakeProcess([
        '"ready"\n',
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [ctrl]}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: uia_proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    ocr_calls = []
    ocr = LocalOCREngine(ocr_provider=lambda b: ocr_calls.append(b) or [])
    vlm = _StubVLM(GroundingResult(found=False, label="Reload"))

    resolver = HybridTargetResolver(
        uia_bridge=uia,
        ocr_engine=ocr,
        vlm_grounding=vlm,
        screen_capturer=lambda: (b"png", 0, 0, 1000, 1000),
    )
    res = resolver.resolve("Reload button")
    assert res.source == "uia"
    assert res.grounding.found is True
    assert res.grounding.x == 130
    assert res.grounding.y == 55
    assert ocr_calls == []
    assert vlm.calls == []


def test_hybrid_resolver_uses_uia_when_window_query_matches_foreground():
    ctrl = {
        "id": _CTRL_TOKEN,
        "role": "button",
        "name": "Reload",
        "x": 100,
        "y": 40,
        "width": 60,
        "height": 30,
    }
    uia_proc = _FakeProcess([
        '"ready"\n',
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [ctrl]}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: uia_proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    vlm = _StubVLM(GroundingResult(found=False, label="Reload"))
    resolver = HybridTargetResolver(
        uia_bridge=uia,
        ocr_engine=LocalOCREngine(ocr_provider=lambda _: []),
        vlm_grounding=vlm,
        screen_capturer=lambda: (b"png", 0, 0, 1000, 1000),
        foreground_title_fn=lambda: "(21) YouTube - Google Chrome",
    )
    res = resolver.resolve("Reload", window_query="Chrome")
    assert res.source == "uia"
    assert res.grounding.found is True
    assert vlm.calls == []


def test_hybrid_resolver_falls_back_to_local_ocr_then_vlm():
    # UIA returns empty controls
    uia_proc = _FakeProcess([
        '"ready"\n',
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": []}) + "\n",
        json.dumps({"id": 2, "window": _WIN_TOKEN, "controls": []}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: uia_proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    ocr = LocalOCREngine(
        ocr_provider=lambda _: [
            OCRLine(text="Submit", words=[OCRWord("Submit", 400, 500, 500, 540)])
        ]
    )
    vlm = _StubVLM(GroundingResult(found=True, x=900, y=900, label="Fallback"))

    resolver = HybridTargetResolver(
        uia_bridge=uia,
        ocr_engine=ocr,
        vlm_grounding=vlm,
        screen_capturer=lambda: (b"png", 0, 0, 1000, 1000),
    )

    # Tier 2: OCR hits "Submit"
    hit_ocr = resolver.resolve("Submit")
    assert hit_ocr.source == "local_ocr"
    assert hit_ocr.grounding.x == 450
    assert hit_ocr.grounding.y == 520
    assert vlm.calls == []

    # Tier 3: VLM fallback when neither UIA nor OCR finds "Missing Icon"
    hit_vlm = resolver.resolve("Missing Icon")
    assert hit_vlm.source == "vlm"
    assert hit_vlm.grounding.x == 900
    assert len(vlm.calls) == 1


def test_gui_navigator_uses_native_uia_press_for_buttons():
    ctrl = {
        "id": _CTRL_TOKEN,
        "role": "button",
        "name": "Save",
        "x": 200,
        "y": 100,
        "width": 80,
        "height": 40,
    }
    uia_proc = _FakeProcess([
        '"ready"\n',
        json.dumps({"id": 1, "window": _WIN_TOKEN, "controls": [ctrl]}) + "\n",
        json.dumps({"id": 2, "window": _WIN_TOKEN, "controls": [ctrl], "pressed": True}) + "\n",
    ])
    uia = UIABridge(
        process_factory=lambda: uia_proc,
        pid_provider=lambda: 999,
        bounds_provider=lambda: ScreenBounds(0, 0, 1000, 1000),
        is_windows=True,
    )
    resolver = HybridTargetResolver(
        uia_bridge=uia,
        ocr_engine=LocalOCREngine(ocr_provider=lambda _: []),
        vlm_grounding=_StubVLM(GroundingResult(found=False)),
        screen_capturer=lambda: (b"png", 0, 0, 1000, 1000),
    )

    out = gui_navigator(
        {"action": "click", "description": "Save"},
        resolver=resolver,
        uia_bridge=uia,
    )
    assert "invoked button natively via UIA" in out
    assert "[via uia]" in out
