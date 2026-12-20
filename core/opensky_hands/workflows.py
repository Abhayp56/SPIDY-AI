"""
core/opensky_hands/workflows.py — Deterministic Parameterized Desktop Workflows.

Adapted from Opensky's `app/workflows.js`:
  - Compiles 1-16 local steps into validated, deterministic templates.
  - Supports `{{field}}` placeholders ONLY in designated text/target slots
    so runtime inputs can never inject new commands.
  - Atomically persists workflows to `memory/workflows.json` (or injected path).
  - Replays steps sequentially under `SafetyGuard` human-takeover protection.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.opensky_hands.guard import HumanTakeoverError, SafetyGuard, TargetChangedError, get_safety_guard

MAX_WORKFLOW_STEPS = 16
_FIELD_RE = re.compile(r"^\{\{([a-z][a-z0-9_]{0,31})\}\}$", re.IGNORECASE)
_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9 _-]{0,63}$")

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
_DEFAULT_WORKFLOW_FILE = _BASE_DIR / "memory" / "workflows.json"


@dataclass(frozen=True)
class WorkflowStep:
    """Single compiled workflow step."""
    action: str  # "open" | "scroll" | "press" | "type" | "click" | "wait" | "wait_for" | "expect"
    text: Optional[str] = None
    dy: int = 0
    field: Optional[str] = None


@dataclass(frozen=True)
class CompiledWorkflow:
    """Validated workflow template with declared input fields."""
    steps: List[WorkflowStep]
    fields: List[str] = field(default_factory=list)


def parse_local_step(line: str) -> WorkflowStep:
    """Parse a single local command line into a WorkflowStep, or raise ValueError."""
    if not isinstance(line, str) or len(line) > 5000:
        raise ValueError("Expected a local command string (max 5000 chars).")
    cmd = line.strip()
    if not cmd:
        raise ValueError("Workflow step cannot be empty.")

    low = cmd.lower()
    if low == "wait":
        return WorkflowStep(action="wait")

    if low in ("scroll up", "scroll down"):
        return WorkflowStep(action="scroll", dy=300 if low == "scroll up" else -300)

    m_open = re.match(r"^open\s+(.+)$", cmd, re.IGNORECASE)
    if m_open:
        return WorkflowStep(action="open", text=m_open.group(1).strip())

    m_press = re.match(r"^press\s+([a-z0-9+\-_.,/=\[\]]+)$", cmd, re.IGNORECASE)
    if m_press:
        return WorkflowStep(action="press", text=m_press.group(1).strip().lower())

    m_type = re.match(r"^type\s+(.+)$", cmd, re.IGNORECASE)
    if m_type:
        val = m_type.group(1).strip()
        fm = _FIELD_RE.match(val)
        if not fm:
            raise ValueError("Workflow 'type' steps must use a placeholder like: type {{query}}")
        return WorkflowStep(action="type", text=val, field=fm.group(1))

    m_wait_for = re.match(r"^wait\s+for\s+(.+)$", cmd, re.IGNORECASE)
    if m_wait_for:
        val = m_wait_for.group(1).strip()
        fm = _FIELD_RE.match(val)
        if fm:
            return WorkflowStep(action="wait_for", text=val, field=fm.group(1))
        if "{" in val or "}" in val:
            raise ValueError("Invalid placeholder in wait for step.")
        return WorkflowStep(action="wait_for", text=val)

    m_expect = re.match(r"^expect\s+(.+)$", cmd, re.IGNORECASE)
    if m_expect:
        val = m_expect.group(1).strip()
        fm = _FIELD_RE.match(val)
        if fm:
            return WorkflowStep(action="expect", text=val, field=fm.group(1))
        if "{" in val or "}" in val:
            raise ValueError("Invalid placeholder in expect step.")
        return WorkflowStep(action="expect", text=val)

    m_click = re.match(r"^click\s+(.+)$", cmd, re.IGNORECASE)
    if m_click:
        val = m_click.group(1).strip()
        fm = _FIELD_RE.match(val)
        if fm:
            return WorkflowStep(action="click", text=val, field=fm.group(1))
        if "{" in val or "}" in val:
            raise ValueError("Invalid placeholder in click step.")
        return WorkflowStep(action="click", text=val)

    raise ValueError(f"Unsupported workflow step: '{cmd}'")


def compile_workflow(lines: List[str]) -> CompiledWorkflow:
    """Compile and validate 1..16 workflow step strings."""
    if not isinstance(lines, list) or not lines or len(lines) > MAX_WORKFLOW_STEPS:
        raise ValueError(f"Expected 1-{MAX_WORKFLOW_STEPS} workflow steps.")
    steps: List[WorkflowStep] = []
    fields: List[str] = []
    seen_fields = set()
    for line in lines:
        step = parse_local_step(line)
        if step.field and step.field not in seen_fields:
            seen_fields.add(step.field)
            fields.append(step.field)
        steps.append(step)
    return CompiledWorkflow(steps=steps, fields=fields)


def bind_workflow(
    compiled: CompiledWorkflow,
    inputs: Optional[Dict[str, str] | str] = None,
) -> List[WorkflowStep]:
    """Bind runtime inputs into a CompiledWorkflow with strict validation."""
    bound_map: Dict[str, str] = {}
    if isinstance(inputs, str):
        stripped = inputs.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError as e:
                raise ValueError("Check the workflow JSON inputs.") from e
            if not isinstance(parsed, dict):
                raise ValueError("Workflow JSON inputs must be an object.")
            bound_map = parsed
        elif len(compiled.fields) == 1 and stripped:
            bound_map = {compiled.fields[0]: stripped}
        elif stripped:
            raise ValueError(
                f"Expected JSON inputs for fields: {', '.join(compiled.fields)}"
                if compiled.fields
                else "This workflow takes no inputs."
            )
    elif isinstance(inputs, dict):
        bound_map = inputs
    elif inputs is not None:
        raise ValueError("Invalid workflow inputs.")

    if set(bound_map.keys()) != set(compiled.fields):
        if compiled.fields:
            raise ValueError(f"Expected inputs: {', '.join(compiled.fields)}")
        raise ValueError("This workflow takes no inputs.")

    for key in compiled.fields:
        val = bound_map.get(key)
        if not isinstance(val, str) or not val.strip() or len(val) > 5000:
            raise ValueError(f"Input '{key}' must be a non-empty string (max 5000 chars).")

    concrete: List[WorkflowStep] = []
    for step in compiled.steps:
        text = bound_map[step.field] if step.field else step.text
        if step.action in ("click", "wait_for", "expect") and text is not None and (not text.strip() or len(text) > 96):
            raise ValueError("Target control name must be 1-96 characters.")
        concrete.append(WorkflowStep(action=step.action, text=text, dy=step.dy))
    return concrete


class WorkflowStore:
    """Thread-safe persistent store and deterministic executor for saved workflows."""

    def __init__(
        self,
        storage_path: Optional[Path] = None,
        step_executor: Optional[Callable[[WorkflowStep], str]] = None,
        guard: Optional[SafetyGuard] = None,
    ):
        self._path = Path(storage_path or _DEFAULT_WORKFLOW_FILE)
        self._executor = step_executor or self._default_execute_step
        self._guard = guard or get_safety_guard()
        self._lock = threading.Lock()

    def _load_locked(self) -> Dict[str, List[str]]:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_locked(self, data: Dict[str, List[str]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    def save(self, name: str, steps: List[str]) -> str:
        clean_name = (name or "").strip()
        if not _NAME_RE.match(clean_name):
            raise ValueError("Workflow name must be 1-64 alphanumeric/space/dash characters.")
        compiled = compile_workflow(steps)
        with self._lock:
            data = self._load_locked()
            data[clean_name.lower()] = [s.strip() for s in steps]
            self._save_locked(data)
        fields_info = f" (inputs: {', '.join(compiled.fields)})" if compiled.fields else ""
        return f"Saved workflow '{clean_name}' with {len(compiled.steps)} step(s){fields_info}."

    def delete(self, name: str) -> str:
        key = (name or "").strip().lower()
        with self._lock:
            data = self._load_locked()
            if key not in data:
                return f"Workflow '{name}' not found."
            del data[key]
            self._save_locked(data)
        return f"Deleted workflow '{name}'."

    def list_names(self) -> List[str]:
        with self._lock:
            return sorted(self._load_locked().keys())

    def get(self, name: str) -> Optional[CompiledWorkflow]:
        key = (name or "").strip().lower()
        with self._lock:
            raw = self._load_locked().get(key)
        if not raw:
            return None
        return compile_workflow(raw)

    def run(self, name: str, inputs: Optional[Dict[str, str] | str] = None) -> str:
        compiled = self.get(name)
        if compiled is None:
            return f"Workflow '{name}' not found."
        concrete = bind_workflow(compiled, inputs)
        self._guard.reset()
        start_x, start_y = self._guard.check_takeover()
        self._guard.note_assistant_cursor(start_x, start_y)
        executed = 0
        try:
            for step in concrete:
                self._guard.check_takeover()
                self._executor(step)
                executed += 1
            return f"Completed workflow '{name}' ({executed} step(s))."
        except (HumanTakeoverError, TargetChangedError, RuntimeError) as e:
            return str(e)

    @staticmethod
    def _default_execute_step(step: WorkflowStep) -> str:
        import pyautogui
        import pyperclip

        if step.action == "wait":
            time.sleep(0.4)
            return "waited"
        if step.action == "scroll":
            pyautogui.scroll(step.dy)
            return f"scrolled {step.dy}"
        if step.action == "press" and step.text:
            keys = [k.strip() for k in step.text.split("+") if k.strip()]
            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
            return f"pressed {step.text}"
        if step.action == "type" and step.text is not None:
            pyperclip.copy(step.text)
            pyautogui.hotkey("ctrl", "v")
            return f"typed {len(step.text)} chars"
        if step.action == "click" and step.text:
            from actions.gui_navigator import gui_navigator
            return gui_navigator({"action": "click", "description": step.text})
        if step.action == "open" and step.text:
            from core.opensky_hands.local_router import open_local_target
            return open_local_target(step.text)
        if step.action in ("wait_for", "expect") and step.text:
            from core.opensky_hands.privacy import find_label
            from core.opensky_hands.uia_bridge import get_uia_bridge

            uia = get_uia_bridge()
            deadline = time.monotonic() + (4.0 if step.action == "wait_for" else 0.0)
            while True:
                _, items = uia.snapshot()
                if find_label(items, step.text) is not None:
                    return f"found '{step.text}'"
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Stopped workflow: '{step.text}' not found in active window.")
                time.sleep(0.25)
        return "done"
