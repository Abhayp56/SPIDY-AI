"""Auto-discovered `save_skill` action for S.P.I.D.Y. AI (ASTRA-style)."""

from __future__ import annotations

from typing import Any, Optional

from core.skill_store import SkillStore, get_skill_store


def save_skill(
    parameters: Optional[dict[str, Any]] = None,
    *,
    name: str = "",
    description: str = "",
    steps: str = "",
    store: Optional[SkillStore] = None,
    **_: Any,
) -> str:
    """Save or update a reusable skill (`SKILL.md`) in SkillStore."""
    params = dict(parameters or {})
    if params:
        name = str(params.get("name", name) or "").strip()
        description = str(params.get("description", description) or "").strip()
        steps = str(params.get("steps", steps) or "").strip()

    target_store = store or get_skill_store()
    try:
        spec, created = target_store.save_skill(name=name, description=description, steps=steps)
        verb = "Learned" if created else "Updated"
        return f"{verb} skill '{spec.slug}': {spec.description}"
    except ValueError as e:
        return f"Could not save skill: {e}"


TOOL = {
    "name": "save_skill",
    "description": (
        "Save or update a reusable how-to skill so you can follow it next time "
        "(e.g., when the user says 'remember how to do this', 'learn this skill', "
        "'save this as a skill', or when fixing a step in an existing skill)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {
                "type": "STRING",
                "description": "Short 2-5 word skill name (e.g. 'open morning workspace').",
            },
            "description": {
                "type": "STRING",
                "description": "One line starting with 'When...' saying when to use this skill.",
            },
            "steps": {
                "type": "STRING",
                "description": "Numbered steps that work (exact app, site, menu, or command names; no secrets).",
            },
        },
        "required": ["name", "description", "steps"],
    },
    "handler": save_skill,
}
