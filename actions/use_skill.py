"""Auto-discovered `use_skill` action for S.P.I.D.Y. AI (ASTRA-style)."""

from __future__ import annotations

from typing import Any, Optional

from core.skill_store import SkillStore, get_skill_store


def use_skill(
    parameters: Optional[dict[str, Any]] = None,
    *,
    name: str = "",
    store: Optional[SkillStore] = None,
    **_: Any,
) -> str:
    """Read a saved skill's steps so S.P.I.D.Y. can follow it, or list all saved skills."""
    params = dict(parameters or {})
    if params:
        name = str(params.get("name", name) or "").strip()

    target_store = store or get_skill_store()
    if not name or name.lower() in ("list", "all"):
        skills = target_store.list_skills()
        if not skills:
            return "No skills are saved yet. Teach me one or ask me to remember a workflow!"
        lines = [f"Saved skills ({len(skills)}):"]
        for sp in skills:
            lines.append(f"- {sp.slug}: {sp.description}")
        return "\n".join(lines)

    spec = target_store.read_skill(name)
    if spec is None:
        idx = target_store.skill_index()
        hint = f" Available skills:\n{idx}" if idx else " No skills are saved yet."
        return f'No saved skill named "{name}".{hint}'

    return (
        f"Skill '{spec.slug}' ({spec.description}). Follow these steps using your real listed tools "
        f"(e.g. open_app, browser_control, explorer_copilot, desktop_hands — never invent tool names "
        f"or call dev_agent on a tool error):\n\n"
        f"{spec.steps}"
    )


TOOL = {
    "name": "use_skill",
    "description": (
        "Read a saved/learned skill's step-by-step instructions (from [LEARNED SKILLS]) "
        "before carrying out a matching request, or pass name='list' to list all saved skills."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {
                "type": "STRING",
                "description": "Skill name or slug to load, or 'list' to see all saved skills.",
            },
        },
        "required": ["name"],
    },
    "handler": use_skill,
}
