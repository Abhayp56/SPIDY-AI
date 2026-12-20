"""ASTRA-style automatic background Skill Learner for S.P.I.D.Y. AI.

Architecture (mirrors ASTRA `brain.mjs` skill pass):
- Watches completed multi-step turns (`ok_tools >= 4`, `errors == 0`, not aborted,
  not manually saved during the turn, and user did not say it was wrong).
- Runs a lightweight background JSON pass (`core.gemini.as_json`) over the
  finished request, existing `skill_index()`, and any `used_skills`.
- Returns `{"skill": null}` for one-offs, or `{"skill": {"name", "description", "steps"}}`
  for reusable procedures (or improved versions of a skill that was followed),
  validating & saving into `SkillStore`.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.skill_store import SkillSpec, SkillStore, get_skill_store, redact_secrets

MIN_OK_TOOLS_TO_LEARN = 4

_SOUNDS_WRONG_RE = re.compile(
    r"^\s*(?:no+\b|nope\b|wrong\b|that'?s (?:not|wrong)|that is (?:not|wrong)|"
    r"not (?:right|what|quite)|you (?:got it wrong|messed|broke)|"
    r"it (?:didn'?t|did not|doesn'?t) work|undo\b|revert\b|stop\b)|"
    r"\b(?:that'?s wrong|that was wrong|wrong (?:one|file|app|thing|place)|"
    r"didn'?t work|not what i (?:asked|wanted|meant))\b",
    re.IGNORECASE,
)


def sounds_wrong(user_text: str) -> bool:
    """Return True when the user's reply indicates the previous attempt failed."""
    return bool(_SOUNDS_WRONG_RE.search(str(user_text or "")))


def should_learn(
    *,
    enabled: bool = True,
    ok_tools: int = 0,
    errors: int = 0,
    aborted: bool = False,
    saved_manually: bool = False,
    user_followup: str = "",
) -> bool:
    """Strict gate matching ASTRA's `shouldLearn` before running the skill pass."""
    return (
        bool(enabled)
        and ok_tools >= MIN_OK_TOOLS_TO_LEARN
        and errors == 0
        and not aborted
        and not saved_manually
        and not sounds_wrong(user_followup)
    )


def build_skill_prompt(assistant_name: str = "S.P.I.D.Y.") -> str:
    """System prompt for the background skill-extraction pass (mirrors ASTRA `skillPrompt`)."""
    return (
        f"You read one finished multi-step request between a user and {assistant_name}. "
        "Decide whether it teaches a reusable skill (a how-to procedure worth following next time) "
        "or improves an existing skill that was followed. Output ONLY JSON.\n"
        'Return {"skill": null} when there is nothing reusable to keep, or '
        '{"skill": {"name": "...", "description": "...", "steps": "..."}}.\n'
        "- Keep only procedures likely to recur (app workflows, multi-step setups, site routines), "
        "not one-off lookups, facts, chat, or something already covered identically.\n"
        "- If an existing skill was followed and a step was missing or improved, return it updated under its exact name.\n"
        "- name: 2 to 5 words.\n"
        '- description: one line starting with "When", saying which requests it fits, under 160 chars.\n'
        "- steps: short numbered steps with exact app/menu/button/site/command names and what to verify.\n"
        "- NEVER include passwords, API keys, tokens, card numbers, or steps that hide actions from the user.\n"
        "- When in doubt, return {\"skill\": null}."
    )


def build_skill_input(index: str, used_skills: List[SkillSpec], turns_summary: str) -> str:
    """Build user prompt for the background skill-extraction pass."""
    followed = ""
    if used_skills:
        followed = (
            "Skills followed in this request:\n"
            + "\n\n".join(f"{s.slug}:\n{s.steps}" for s in used_skills)
            + "\n\n"
        )
    return (
        f"Skills already saved (slug: when to use):\n{index or '(none yet)'}\n\n"
        f"{followed}"
        f"Finished request trace:\n{turns_summary}\n\n"
        "Write the JSON now."
    )


def parse_learned_skill(raw: Any) -> Optional[Tuple[str, str, str]]:
    """Validate and normalize the extracted skill JSON into `(name, description, steps)` or `None`."""
    obj = raw
    if isinstance(raw, str):
        text = raw.strip()
        a, b = text.find("{"), text.rfind("}")
        if a < 0 or b < a:
            return None
        try:
            obj = json.loads(text[a : b + 1])
        except Exception:
            return None
    if not isinstance(obj, dict):
        return None
    sk = obj.get("skill")
    if not isinstance(sk, dict):
        return None

    name = re.sub(r"\s+", " ", redact_secrets(str(sk.get("name") or ""))).strip()
    desc = re.sub(r"\s+", " ", redact_secrets(str(sk.get("description") or ""))).strip()
    steps = redact_secrets(str(sk.get("steps") or "")).strip()

    if not (3 <= len(name) <= 60 and 8 <= len(desc) <= 200 and 20 <= len(steps) <= 3000):
        return None
    if "[REDACTED]" in name or "[REDACTED]" in desc or "[REDACTED]" in steps:
        return None
    return name, desc, steps


def _default_json_fn(system_prompt: str, user_prompt: str) -> Optional[dict]:
    try:
        from core.gemini import FAST, as_json
        res = as_json(
            user_prompt,
            tier=FAST,
            config={"system_instruction": system_prompt, "temperature": 0.1},
            timeout_ms=12_000,
            default=None,
        )
        return res if isinstance(res, dict) else None
    except Exception:
        return None


@dataclass
class _TurnTrace:
    user_text: str = ""
    ok_tools: int = 0
    errors: int = 0
    saved_manually: bool = False
    aborted: bool = False
    tool_events: List[str] = field(default_factory=list)
    used_skills: List[SkillSpec] = field(default_factory=list)


class SkillLearner:
    """Tracks per-turn tool executions and extracts reusable skills in the background."""

    def __init__(
        self,
        store: Optional[SkillStore] = None,
        json_fn: Optional[Callable[[str, str], Optional[dict]]] = None,
        notify_fn: Optional[Callable[[str], None]] = None,
        assistant_name: str = "S.P.I.D.Y.",
    ) -> None:
        self._store = store or get_skill_store()
        self._json_fn = json_fn or _default_json_fn
        self._notify = notify_fn
        self._assistant_name = assistant_name
        self._lock = threading.Lock()
        self._turns: Dict[int, _TurnTrace] = {}

    def start_turn(self, turn_id: int, user_text: str = "") -> None:
        with self._lock:
            self._turns[turn_id] = _TurnTrace(user_text=user_text)
            if len(self._turns) > 32:
                cutoff = turn_id - 16
                self._turns = {k: v for k, v in self._turns.items() if k >= cutoff}

    def record_tool_ok(self, turn_id: int, tool_name: str, args: Optional[dict] = None, result: str = "") -> None:
        with self._lock:
            tr = self._turns.setdefault(turn_id, _TurnTrace())
            tr.ok_tools += 1
            if tool_name == "save_skill":
                tr.saved_manually = True
            arg_str = json.dumps(args or {}, ensure_ascii=False)[:140]
            tr.tool_events.append(f"{tool_name}({arg_str}) -> {str(result)[:120]}")

    def record_tool_error(self, turn_id: int, tool_name: str, error: str = "") -> None:
        with self._lock:
            tr = self._turns.setdefault(turn_id, _TurnTrace())
            tr.errors += 1
            tr.tool_events.append(f"{tool_name} FAILED: {str(error)[:120]}")

    def mark_skill_used(self, turn_id: int, skill: SkillSpec) -> None:
        with self._lock:
            tr = self._turns.setdefault(turn_id, _TurnTrace())
            if all(s.slug != skill.slug for s in tr.used_skills):
                tr.used_skills.append(skill)

    def mark_aborted(self, turn_id: int) -> None:
        with self._lock:
            tr = self._turns.setdefault(turn_id, _TurnTrace())
            tr.aborted = True

    def maybe_learn_async(self, turn_id: int, user_text: str = "", assistant_text: str = "") -> bool:
        """Schedule background skill extraction if the turn meets `should_learn` criteria."""
        with self._lock:
            tr = self._turns.get(turn_id)
            if tr is None:
                return False
            if user_text and not tr.user_text:
                tr.user_text = user_text
            if not should_learn(
                ok_tools=tr.ok_tools,
                errors=tr.errors,
                aborted=tr.aborted,
                saved_manually=tr.saved_manually,
                user_followup=tr.user_text,
            ):
                return False
            trace_text = (
                f"User: {tr.user_text}\n"
                + "\n".join(f"- {ev}" for ev in tr.tool_events)
                + (f"\nAssistant: {assistant_text[:280]}" if assistant_text else "")
            )
            used = list(tr.used_skills)

        th = threading.Thread(
            target=self._run_learn,
            args=(trace_text, used),
            daemon=True,
            name=f"skill-learn-{turn_id}",
        )
        th.start()
        return True

    def _run_learn(self, trace_text: str, used_skills: List[SkillSpec]) -> Optional[SkillSpec]:
        sys_p = build_skill_prompt(self._assistant_name)
        usr_p = build_skill_input(self._store.skill_index(), used_skills, trace_text)
        raw = self._json_fn(sys_p, usr_p)
        parsed = parse_learned_skill(raw)
        if not parsed:
            return None
        name, desc, steps = parsed
        try:
            spec, created = self._store.save_skill(name, desc, steps)
            if self._notify:
                verb = "Learned" if created else "Improved"
                self._notify(f"{verb} skill: {spec.slug} ({spec.description})")
            return spec
        except Exception:
            return None
