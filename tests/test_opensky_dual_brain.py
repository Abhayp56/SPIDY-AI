"""
Tests for Dual-Brain Goal Execution:
  - Brain 1 (Vision / UIA) <-> Brain 2 (FreeAI https://www.freeai.com/api/v1)
"""
from __future__ import annotations

import json

from core.gui_grounding import GroundingResult
from core.opensky_hands.freeai_client import (
    FREEAI_BASE_URL,
    FreeAIClient,
    get_freeai_key,
    get_freeai_model,
)
from core.opensky_hands.goal_runner import GuiGoalRunner
from core.opensky_hands.guard import SafetyGuard
from core.opensky_hands.kill_switch import KillSwitch
from core.opensky_hands.preferences import get_speed_settings
from core.opensky_hands.privacy import FocusInfo, ScreenBounds
from core.opensky_hands.resolver import ResolvedTarget


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def test_freeai_client_request_format():
    captured = {}

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResponse(200, {"choices": [{"message": {"content": '{"done": true, "summary": "ok"}'}}]})

    client = FreeAIClient(api_key="fai_test_123", model="auto/reasoning:free", post_fn=_fake_post)
    assert client.is_configured is True
    out = client.chat([{"role": "user", "content": "hello"}])
    assert '"done": true' in out
    assert captured["url"] == f"{FREEAI_BASE_URL}/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer fai_test_123"
    assert captured["json"]["model"] == "auto/reasoning:free"


def test_freeai_config_helpers():
    cfg = lambda: {"freeai_api_key": "  fai_abc  ", "freeai_model": "auto/coding:free"}
    assert get_freeai_key(cfg) == "fai_abc"
    assert get_freeai_model(cfg) == "auto/coding:free"


def test_dual_brain_dialogue_ask_vision_then_execute_and_finish():
    vision_questions = []
    brain2_turns = [
        # Step 0, Turn 1: Brain 2 asks Brain 1 (Vision) where the Save button is
        json.dumps({"ask_vision": "Where is the Save button in 0-1000 coordinates?"}),
        # Step 0, Turn 2: Brain 2 uses Brain 1's answer to click
        json.dumps({
            "done": False,
            "summary": "Clicking Save",
            "step": {"action": "click", "x": 420, "y": 810, "reason": "Click Save button"},
        }),
        # Step 1: Brain 2 verifies goal is done
        json.dumps({"done": True, "summary": "Saved the document using dual-brain collaboration."}),
    ]

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(200, {"choices": [{"message": {"content": brain2_turns.pop(0)}}]})

    def _fake_vision(jpeg, question):
        vision_questions.append(question)
        if "Verify whether this goal is genuinely complete" in question:
            return "YES: The document is visibly saved."
        if "Where is the Save button" in question:
            return "The Save button is at (420, 810)."
        return "Notepad is open with unsaved text."

    executed = []
    ks = KillSwitch()
    guard = SafetyGuard(
        uia_bridge=type("_U", (), {"focus": lambda self: None})(),
        cursor_provider=lambda: (100, 100),
        patch_capturer=lambda x, y: None,
        kill_switch=ks,
    )
    uia = type("_UIA", (), {"snapshot": lambda self, bounds=None: (None, [])})()

    runner = GuiGoalRunner(
        uia_bridge=uia,
        guard=guard,
        screen_capturer=lambda: (b"jpeg", ScreenBounds(0, 0, 1000, 1000)),
        vision_fn=_fake_vision,
        freeai_client=FreeAIClient(api_key="fai_test_123", post_fn=_fake_post),
        step_executor=lambda step, bounds, speed: executed.append((step.action, step.x, step.y)) or "clicked",
        speed_provider=lambda: get_speed_settings(lambda: {"speed_profile": "fast"}),
        policy_provider=lambda: "never",
    )

    result = runner.run("Save the document")
    assert "Saved the document using dual-brain collaboration." in result
    assert executed == [("click", 420, 810)]
    assert any("Where is the Save button" in q for q in vision_questions)


def test_dual_brain_target_grounding_and_done_rejection():
    # Step 0: Brain 2 tries premature done=true -> Brain 1 says NO -> Brain 2 clicks named target -> Brain 1 says YES
    brain2_turns = [
        json.dumps({"done": True, "summary": "Premature claim"}),
        json.dumps({
            "done": False,
            "summary": "Clicking Save target",
            "step": {"action": "click", "target": "Save"},
        }),
        json.dumps({"done": True, "summary": "Actually saved now."}),
    ]
    verify_calls = [0]

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(200, {"choices": [{"message": {"content": brain2_turns.pop(0)}}]})

    def _fake_vision(jpeg, question):
        if "Verify whether this goal is genuinely complete" in question:
            verify_calls[0] += 1
            return "NO: Save dialog is still open." if verify_calls[0] == 1 else "YES: Saved."
        return "Save dialog is open."

    class _StubResolver:
        def resolve(self, desc, window_query=None):
            return ResolvedTarget(
                grounding=GroundingResult(found=True, x=640, y=480, label="Save", element_type="button"),
                source="local_ocr",
            )

    executed = []
    guard = SafetyGuard(
        uia_bridge=type("_U", (), {"focus": lambda self: None})(),
        cursor_provider=lambda: (100, 100),
        patch_capturer=lambda x, y: None,
        kill_switch=KillSwitch(),
    )
    uia = type("_UIA", (), {"snapshot": lambda self, bounds=None: (None, [])})()

    runner = GuiGoalRunner(
        uia_bridge=uia,
        guard=guard,
        resolver=_StubResolver(),
        screen_capturer=lambda: (b"jpeg", ScreenBounds(0, 0, 1000, 1000)),
        vision_fn=_fake_vision,
        freeai_client=FreeAIClient(api_key="fai_test_123", post_fn=_fake_post),
        step_executor=lambda step, bounds, speed: executed.append((step.action, step.target, step.x, step.y)) or "clicked",
        speed_provider=lambda: get_speed_settings(lambda: {"speed_profile": "fast"}),
        policy_provider=lambda: "never",
    )

    out = runner.run("Save file")
    assert "Actually saved now." in out
    assert executed == [("click", "Save", 640, 480)]
    assert verify_calls[0] == 2


def test_popup_steals_focus_cancels_misclick_and_pauses_on_sensitive_popup():
    win_main = "a" * 64
    win_popup = "b" * 64
    # focus() sequence:
    #   step 0 pre_focus -> win_main
    #   step 0 verify_window_before_click -> win_popup (popup appeared while Brain 2 planned!)
    #   step 1 pre_focus -> win_popup
    focus_seq = [
        FocusInfo(window=win_main),
        FocusInfo(window=win_popup),
        FocusInfo(window=win_popup),
    ]
    brain2_turns = [
        json.dumps({"done": False, "step": {"action": "click", "target": "Next"}}),
        json.dumps({"pause_for_user": "Windows UAC password prompt appeared."}),
    ]

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(200, {"choices": [{"message": {"content": brain2_turns.pop(0)}}]})

    class _PopupUIA:
        def focus(self):
            return focus_seq.pop(0) if focus_seq else FocusInfo(window=win_popup)

        def snapshot(self, bounds=None):
            return win_main, []

    class _StubResolver:
        def resolve(self, desc, window_query=None):
            return ResolvedTarget(
                grounding=GroundingResult(found=True, x=300, y=300, label=desc, element_type="button"),
                source="local_ocr",
            )

    executed = []
    uia = _PopupUIA()
    guard = SafetyGuard(
        uia_bridge=uia,
        cursor_provider=lambda: (100, 100),
        patch_capturer=lambda x, y: None,
        kill_switch=KillSwitch(),
    )
    runner = GuiGoalRunner(
        uia_bridge=uia,
        guard=guard,
        resolver=_StubResolver(),
        screen_capturer=lambda: (b"jpeg", ScreenBounds(0, 0, 1000, 1000)),
        vision_fn=lambda img, q: "A UAC password dialog is on screen.",
        freeai_client=FreeAIClient(api_key="fai_test_123", post_fn=_fake_post),
        step_executor=lambda step, bounds, speed: executed.append(step.action) or "clicked",
        speed_provider=lambda: get_speed_settings(lambda: {"speed_profile": "fast"}),
        policy_provider=lambda: "never",
    )

    out = runner.run("Install update")
    # Step 0 click was cancelled when popup appeared; step 1 paused for user!
    assert executed == []
    assert "Paused · Windows UAC password prompt appeared." in out
