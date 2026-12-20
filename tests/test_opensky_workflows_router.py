"""
Tests for Phase 5: Deterministic Workflows and 4-Tier LocalRouter.
"""
from __future__ import annotations

import pytest

from core.gui_grounding import GroundingResult
from core.opensky_hands.guard import HumanTakeoverError, SafetyGuard
from core.opensky_hands.local_router import LocalRouter
from core.opensky_hands.resolver import ResolvedTarget
from core.opensky_hands.workflows import (
    WorkflowStore,
    bind_workflow,
    compile_workflow,
)


def test_compile_and_bind_workflow_valid_and_rejects_injection():
    compiled = compile_workflow(["open downloads", "wait", "type {{query}}", "press enter"])
    assert compiled.fields == ["query"]

    bound = bind_workflow(compiled, "invoice 2026")
    assert len(bound) == 4
    assert bound[2].text == "invoice 2026"

    with pytest.raises(ValueError, match="placeholder"):
        compile_workflow(["type literal text without placeholder"])

    with pytest.raises(ValueError, match="Expected inputs"):
        bind_workflow(compiled, None)


def test_workflow_store_save_list_run_and_delete(tmp_path):
    executed = []
    cursor = [100, 100]
    move_on_step = [False]

    def _exec(step):
        executed.append((step.action, step.text, step.dy))
        if move_on_step[0]:
            cursor[0] = 500
        return "ok"

    guard = SafetyGuard(
        uia_bridge=type("_U", (), {"focus": lambda self: None})(),
        cursor_provider=lambda: (cursor[0], cursor[1]),
        patch_capturer=lambda x, y: None,
    )
    store = WorkflowStore(
        storage_path=tmp_path / "workflows.json",
        step_executor=_exec,
        guard=guard,
    )

    msg = store.save("Quick Search", ["scroll down", "type {{term}}", "press enter"])
    assert "Saved workflow 'Quick Search'" in msg
    assert store.list_names() == ["quick search"]

    run_msg = store.run("Quick Search", "spidy ai")
    assert "Completed workflow 'Quick Search' (3 step(s))" in run_msg
    assert executed == [
        ("scroll", None, -300),
        ("type", "spidy ai", 0),
        ("press", "enter", 0),
    ]

    # Human takeover mid-workflow aborts cleanly
    move_on_step[0] = True
    abort_msg = store.run("Quick Search", "test")
    assert "Paused · You took control" in abort_msg

    assert "Deleted" in store.delete("Quick Search")
    assert store.list_names() == []


def test_local_router_four_tiers_and_passthrough(tmp_path):
    calls = []

    class _StubNumbers:
        active = False

        def show(self):
            self.active = True
            return "Showing 3 numbered controls."

        def clear(self):
            self.active = False
            return "Numbers hidden."

        def click(self, n):
            return f"Clicked #{n}."

    class _StubResolver:
        def resolve(self, desc, window_query=None, allow_vlm_fallback=True):
            assert allow_vlm_fallback is False
            if desc.lower() == "search":
                return ResolvedTarget(
                    grounding=GroundingResult(found=True, x=400, y=50, label="Search"),
                    source="uia",
                )
            return ResolvedTarget(grounding=GroundingResult(found=False, label=desc), source="none")

    guard = SafetyGuard(
        uia_bridge=type("_U", (), {"focus": lambda self: None})(),
        cursor_provider=lambda: (0, 0),
        patch_capturer=lambda x, y: None,
    )
    store = WorkflowStore(
        storage_path=tmp_path / "wf.json",
        step_executor=lambda s: calls.append(("wf_step", s.action, s.text)) or "ok",
        guard=guard,
    )
    router = LocalRouter(
        numbered_manager=_StubNumbers(),
        workflow_store=store,
        resolver=_StubResolver(),
        open_fn=lambda name: f"Opened {name}.",
        scroll_fn=lambda dy: calls.append(("scroll", dy)),
        press_fn=lambda sc: calls.append(("press", sc)),
        pointer_fn=lambda x, y: calls.append(("point", x, y)),
    )

    # Tier 1: Numbers
    r1 = router.try_handle("show numbers")
    assert r1.handled and r1.tier == "numbers"
    r1c = router.try_handle("click 2")
    assert r1c.handled and "Clicked #2" in r1c.message

    # Tier 2: Shortcuts
    r2a = router.try_handle("scroll down")
    assert r2a.handled and r2a.tier == "shortcut"
    r2b = router.try_handle("open downloads")
    assert r2b.handled and r2b.message == "Opened downloads."
    r2c = router.try_handle("press ctrl+c")
    assert r2c.handled and r2c.message == "Pressed ctrl+c."

    # Tier 3: Workflows
    r3_save = router.try_handle("save workflow greet: type {{name}}; press enter")
    assert r3_save.handled and r3_save.tier == "workflow"
    r3_run = router.try_handle("run workflow greet with Alice")
    assert r3_run.handled and "Completed workflow 'greet'" in r3_run.message

    # Tier 4: Local pointing
    r4 = router.try_handle("point to the Search")
    assert r4.handled and r4.tier == "point" and "[via uia]" in r4.message

    # Complex request must pass through to S.P.I.D.Y. AI brain
    r_brain = router.try_handle("summarize my unread emails and draft replies")
    assert r_brain.handled is False
