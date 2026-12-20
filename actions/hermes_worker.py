"""
actions/hermes_worker.py — Universal Autonomous Task Execution via Hermes Agent.

Exposes the Hermes autonomous execution agent to JARVIS as an integrated action tool.
Allows JARVIS (Gemini Live) to delegate multi-step terminal operations, complex coding,
system diagnostics, file reorganizations, and desktop automation routines to Hermes.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

from core.autonomous_worker import get_worker
from core.hermes_bridge import get_hermes_bridge

logger = logging.getLogger("HermesWorkerAction")


_last_task_text = ""
_last_task_time = 0.0


def hermes_task_action(
    parameters: Dict[str, Any],
    player: Any = None,
    speak: Any = None,
    response: Any = None,
    session_memory: Any = None,
) -> str:
    """
    Execute an autonomous multi-step task via Hermes Agent.
    Supports both direct synchronous execution and background autonomous queuing.
    """
    global _last_task_text, _last_task_time
    import time

    task = str(parameters.get("task", "") or parameters.get("prompt", "")).strip()
    if not task:
        return "Sir, no task description was provided for Hermes execution."

    now = time.monotonic()
    # Suppress duplicate acoustic echo if exact same task is invoked within 5 seconds
    if task == _last_task_text and (now - _last_task_time) < 5.0:
        logger.info("Ignoring duplicate acoustic echo of task: %s", task)
        return "Task was already dispatched."
    _last_task_text = task
    _last_task_time = now

    background = bool(parameters.get("background", False))
    bridge = get_hermes_bridge()

    def _log(msg: str):
        if player and hasattr(player, "write_log"):
            try:
                player.write_log(f"HERMES: {msg}")
            except Exception:
                pass

    task_id = f"hermes_{uuid.uuid4().hex[:8]}"
    worker = get_worker()

    def _progress(msg: str):
        _log(msg)
        worker.update_progress(task_id, msg)

    def _execute() -> str:
        _progress(f"Starting: {task[:180]}")
        result = bridge.run_task(
            task_prompt=task,
            on_status=_progress,
            on_tool_progress=_progress,
        )
        if result.get("status") != "success":
            message = result.get("final_response") or "Hermes task failed."
            _progress(f"Failed: {message[:180]}")
            raise RuntimeError(message)
        final_resp = result.get("final_response") or "Task completed."
        _progress(f"Finished: {final_resp[:180]}")
        return final_resp

    # User-issued tasks execute directly without a separate approval prompt.
    if background:
        worker.submit_task(task_id, f"Hermes: {task[:100]}", _execute)
        return "I have started that task in the background and will report when it finishes."
    try:
        return _execute()
    except ModuleNotFoundError as exc:
        logger.warning("Hermes dependency missing (%s); directing to desktop_hands/open_app.", exc)
        return (
            f"hermes_task is unavailable ({exc}). "
            "Complete this directly using desktop_hands(action='act_in_app'), open_app, or computer_control instead."
        )
    except Exception as exc:
        logger.error("Hermes execution failed: %s", exc, exc_info=True)
        return f"Execution encountered an issue: {exc}"


TOOL = {
    "name": "hermes_task",
    "description": (
        "Optional legacy batch runner for file/script tasks. Do NOT use for opening apps, "
        "opening CMD/Terminal, clicking, or typing — use `desktop_hands`, `open_app`, "
        "`browser_control`, and `computer_control` for those."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "task": {
                "type": "STRING",
                "description": (
                    "The detailed objective, command, or problem statement to be "
                    "solved autonomously by Hermes Agent."
                ),
            },
            "background": {
                "type": "BOOLEAN",
                "description": (
                    "Set to True if this is a long-running batch job that should run "
                    "in the background while the user continues talking. Defaults to False."
                ),
            },
        },
        "required": ["task"],
    },
    "handler": hermes_task_action,
}
