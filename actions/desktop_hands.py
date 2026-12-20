"""
actions/desktop_hands.py — Opensky-inspired Set-of-Mark & Virtual Pointer Tool.

Auto-discovered by `core/action_loader.py`. Exposes:
  - show_numbers: overlay numbered badges (1-48) on clickable controls in the active window
  - hide_numbers: dismiss numbered badges
  - click_number: click a numbered badge (1-48)
  - point: point the virtual blue pointer at a UI element without clicking
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from core.opensky_hands.numbers import get_numbered_manager
from core.opensky_hands.resolver import get_hybrid_resolver
from core.opensky_hands.workflows import WorkflowStore


def desktop_hands(
    parameters: Optional[Dict[str, Any]] = None,
    player: Any = None,
    speak: Any = None,
    numbered_manager: Any = None,
    resolver: Any = None,
    pointer_overlay: Any = None,
    workflow_store: Any = None,
    **kwargs,
) -> str:
    """Execute Set-of-Mark numbered control, virtual pointer, or workflow actions."""
    params = parameters or {}
    action = str(params.get("action", "")).strip().lower()
    mgr = numbered_manager or get_numbered_manager()
    wf_store = workflow_store or WorkflowStore()

    if action in ("show_numbers", "show"):
        return mgr.show()

    if action in ("hide_numbers", "hide", "clear"):
        return mgr.clear()

    if action in ("click_number", "click"):
        raw_num = params.get("number")
        try:
            num = int(raw_num)
        except (TypeError, ValueError):
            return "Please provide a valid control number (1-48)."
        return mgr.click(num)

    if action == "point":
        desc = str(params.get("description", "")).strip()
        if not desc:
            return "Please provide a description of the UI element to point to."
        active_resolver = resolver or get_hybrid_resolver()
        resolved = active_resolver.resolve(desc, window_query=params.get("window"))
        res = resolved.grounding
        if not res.found:
            return res.summary()
        ptr = pointer_overlay
        if ptr is None:
            try:
                from ui_pointer import get_virtual_pointer
                ptr = get_virtual_pointer()
            except Exception:
                ptr = None
        if ptr is not None:
            ptr.point_at(res.x, res.y, tap=False)
        return f"Pointed to '{res.label}' at ({res.x}, {res.y}) [via {resolved.source}]."

    if action == "list_workflows":
        names = wf_store.list_names()
        return ("Saved workflows: " + ", ".join(names)) if names else "No saved workflows yet."

    if action == "save_workflow":
        name = str(params.get("workflow_name", "")).strip()
        steps = params.get("workflow_steps") or params.get("steps") or []
        if not name or not isinstance(steps, list):
            return "Provide workflow_name and a list of steps to save."
        try:
            return wf_store.save(name, [str(s) for s in steps])
        except ValueError as e:
            return str(e)

    if action == "run_workflow":
        name = str(params.get("workflow_name", "")).strip()
        if not name:
            return "Provide workflow_name to run."
        try:
            return wf_store.run(name, params.get("workflow_input"))
        except ValueError as e:
            return str(e)

    if action == "delete_workflow":
        name = str(params.get("workflow_name", "")).strip()
        if not name:
            return "Provide workflow_name to delete."
        return wf_store.delete(name)

    if action == "label":
        from core.opensky_hands.screen_tools import show_screen_label
        text = str(params.get("description") or params.get("text") or "").strip()
        x = int(params.get("x", 500))
        y = int(params.get("y", 140))
        return show_screen_label(text, x=x, y=y)

    if action == "box":
        from core.opensky_hands.screen_tools import show_screen_box
        return show_screen_box(
            x=int(params.get("x", 400)),
            y=int(params.get("y", 400)),
            w=int(params.get("width", 200)),
            h=int(params.get("height", 120)),
            text=str(params.get("description") or "").strip(),
        )

    if action == "copy_region":
        from core.opensky_hands.screen_tools import copy_screen_region_to_clipboard
        return copy_screen_region_to_clipboard(
            x=int(params.get("x", 0)),
            y=int(params.get("y", 0)),
            w=int(params.get("width", 1000)),
            h=int(params.get("height", 1000)),
        )

    if action == "record":
        from core.opensky_hands.screen_tools import record_screen_clip
        return record_screen_clip(seconds=int(params.get("seconds", 5)))

    if action == "read_window":
        from core.opensky_hands.act_in_app import get_batch_engine
        return get_batch_engine().read_window(target=str(params.get("window") or "front"))

    if action == "act_in_app":
        from core.opensky_hands.act_in_app import get_batch_engine
        steps = params.get("steps")
        if not isinstance(steps, list) or not steps:
            return "Provide a non-empty list of step objects in 'steps' for act_in_app."
        return get_batch_engine().act_in_app(steps, target=str(params.get("window") or "front"))

    if action == "run_goal":
        from core.opensky_hands.goal_runner import GuiGoalRunner
        goal = str(params.get("goal") or params.get("description") or "").strip()
        max_steps = max(1, min(20, int(params.get("max_steps", 12))))
        return GuiGoalRunner().run(goal, max_steps=max_steps)

    if action == "guide":
        desc = str(params.get("description") or "").strip()
        if not desc:
            return "Provide a description of the UI element to guide the user to."
        active_resolver = resolver or get_hybrid_resolver()
        resolved = active_resolver.resolve(desc, window_query=params.get("window"))
        res = resolved.grounding
        if not res.found:
            return res.summary()
        ptr = pointer_overlay
        if ptr is None:
            try:
                from ui_pointer import get_virtual_pointer
                ptr = get_virtual_pointer()
            except Exception:
                ptr = None
        if ptr is not None:
            ptr.point_at(res.x, res.y, tap=False)
        from core.opensky_hands.screen_tools import show_screen_box
        if len(res.box_2d) == 4:
            ymin, xmin, ymax, xmax = res.box_2d
            show_screen_box(xmin, ymin, max(20, xmax - xmin), max(20, ymax - ymin), text=res.label)
        return f"Guided user to '{res.label}' at ({res.x}, {res.y}) [via {resolved.source}] without clicking."

    return (
        "Unknown desktop_hands action. Use: read_window, act_in_app, show_numbers, hide_numbers, "
        "click_number, point, guide, run_goal, label, box, copy_region, record, save_workflow, "
        "list_workflows, run_workflow, or delete_workflow."
    )


TOOL = {
    "name": "desktop_hands",
    "description": (
        "ASTRA-style batched desktop automation + Set-of-Mark & Guide Mode. "
        "PREFERRED for multi-step desktop tasks: 'read_window' lists the active window's controls, "
        "and 'act_in_app' runs a sequence of steps in ONE call ({do:'click_text'|'fill'|'click'|'type'|'key'|'scroll'|'wait'|'open'|'copy'|'click_at'}) "
        "and returns 'Now showing:' with updated controls. Also supports 'show_numbers', 'click_number', "
        "'hide_numbers', 'point', 'guide', 'run_goal', 'label', 'box', 'copy_region', 'record', and saved workflows."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "read_window | act_in_app | show_numbers | hide_numbers | click_number | point | guide | run_goal | "
                    "label | box | copy_region | record | save_workflow | list_workflows | run_workflow | delete_workflow"
                ),
            },
            "steps": {
                "type": "ARRAY",
                "items": {"type": "OBJECT"},
                "description": (
                    "For act_in_app: list of step dicts e.g. [{do:'open', text:'https://claude.ai'}, {do:'wait', seconds:3}, "
                    "{do:'fill', field:'message', text:'Hello', submit:true}]. For save_workflow: list of command strings."
                ),
            },
            "goal": {
                "type": "STRING",
                "description": "Multi-step desktop GUI goal for 'run_goal'.",
            },
            "max_steps": {
                "type": "INTEGER",
                "description": "Max Observe-Act-Verify steps (1-20) for 'run_goal'.",
            },
            "number": {
                "type": "INTEGER",
                "description": "1-based control number to click when action is 'click_number'.",
            },
            "description": {
                "type": "STRING",
                "description": "Element description for 'point', or label text for 'label'/'box'.",
            },
            "window": {
                "type": "STRING",
                "description": "Optional window name for 'point'.",
            },
            "x": {"type": "INTEGER", "description": "0-1000 normalized X for label/box/copy_region."},
            "y": {"type": "INTEGER", "description": "0-1000 normalized Y for label/box/copy_region."},
            "width": {"type": "INTEGER", "description": "0-1000 normalized width for box/copy_region."},
            "height": {"type": "INTEGER", "description": "0-1000 normalized height for box/copy_region."},
            "seconds": {"type": "INTEGER", "description": "Duration in seconds (1-30) for 'record'."},
            "workflow_name": {
                "type": "STRING",
                "description": "Workflow name for save_workflow, run_workflow, or delete_workflow.",
            },
            "workflow_steps": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "List of local steps (e.g. ['open notepad', 'wait', 'type {{note}}']) for save_workflow.",
            },
            "workflow_input": {
                "type": "STRING",
                "description": "Input string or JSON object for run_workflow.",
            },
        },
        "required": ["action"],
    },
    "handler": desktop_hands,
}
