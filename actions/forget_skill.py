"""Auto-discovered `forget_skill` action for S.P.I.D.Y. AI (ASTRA-style)."""

from __future__ import annotations

from typing import Any, Optional

from core.skill_store import SkillStore, get_skill_store


def forget_skill(
    parameters: Optional[dict[str, Any]] = None,
    *,
    name: str = "",
    store: Optional[SkillStore] = None,
    **_: Any,
) -> str:
    """Delete a saved skill by name or slug."""
    params = dict(parameters or {})
    if params:
        name = str(params.get("name", name) or "").strip()

    target_store = store or get_skill_store()
    removed = target_store.delete_skill(name)
    if removed is None:
        return f'No saved skill named "{name}" to remove.'
    return f"Forgot skill '{removed.slug}'."


TOOL = {
    "name": "forget_skill",
    "description": "Delete a saved/learned skill when the user asks you to forget or remove it.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {
                "type": "STRING",
                "description": "Name or slug of the skill to forget.",
            },
        },
        "required": ["name"],
    },
    "handler": forget_skill,
}
