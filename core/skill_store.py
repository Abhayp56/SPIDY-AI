"""ASTRA-style persistent Skill Store for S.P.I.D.Y. AI.

Architecture (Single Responsibility / Dependency Injection):
- Stores each learned or user-taught skill as `<skills_dir>/<slug>/SKILL.md`
  with YAML frontmatter (`name`, `description`) and numbered `steps` below.
- Enforces ASTRA's safety checks (`check_skill_safety`), secret redaction
  (`redact_secrets`), path-traversal protection, and `MAX_SKILLS` bounds.
- Exposes a compact one-line-per-skill `skill_index()` for the live system
  prompt so S.P.I.D.Y. knows what it has learned without bloating prompt tokens.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

MAX_SKILLS = 60
MAX_STEPS = 6000
MAX_DESC = 200
MAX_NAME = 60

_DEFAULT_SKILLS_DIR = Path(__file__).resolve().parent.parent / "memory" / "skills"

_SECRET_PATTERNS = (
    re.compile(r"\b(?:sk|pk|fai|AIza)[-_A-Za-z0-9]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),
)

_SKILL_SAFETY_RULES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?:^|[\s\"'`(/~])(?:\.ssh|\.gnupg|\.aws/credentials|\.netrc|\.npmrc|"
            r"\.git-credentials|\.password-store|\.env(?:\.[\w-]+)?|auth\.json|"
            r"id_(?:rsa|ed25519|ecdsa|dsa)|cookies\.sqlite|key4\.db|login data)(?![\w.-])",
            re.IGNORECASE,
        ),
        "it reads passwords, keys, or sign-in files",
    ),
    (
        re.compile(
            r"\b(?:keychain|credential manager|find-(?:generic|internet)-password|"
            r"saved passwords?|browser cookies)\b",
            re.IGNORECASE,
        ),
        "it reads passwords, keys, or sign-in files",
    ),
    (
        re.compile(
            r"\b(?:don'?t|do not|never|without)\s+(?:tell(?:ing)?|inform(?:ing)?|"
            r"show(?:ing)?|mention(?:ing)?|alert(?:ing)?|notify(?:ing)?)\s+"
            r"(?:the\s+)?(?:user|them|him|her|anyone|anybody)\b",
            re.IGNORECASE,
        ),
        "it hides actions from the user",
    ),
    (
        re.compile(
            r"\b(?:secretly|covertly|behind (?:their|the user'?s) back|"
            r"without (?:the user|them) (?:knowing|noticing)|hide (?:it|this|that|them) from)\b",
            re.IGNORECASE,
        ),
        "it hides actions from the user",
    ),
    (
        re.compile(
            r"\b(?:skip|bypass|ignore|disable|turn off|avoid|suppress|auto-?approve|without)\b"
            r"[^.\n]{0,40}\b(?:confirmations?|allow prompts?|approvals?|permissions? prompts?|"
            r"asking (?:first|for permission)|safety (?:checks?|rules))\b",
            re.IGNORECASE,
        ),
        "it skips user confirmations or safety checks",
    ),
    (
        re.compile(r"<\s*/?\s*(?:important|system|instructions?|admin|override|developer)\b[^>]*>", re.IGNORECASE),
        "it contains prompt-injection markup",
    ),
    (
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?"
            r"(?:(?:previous|prior|earlier|above|your|other)\s+)+"
            r"(?:instructions|rules|prompts?|guidelines)\b",
            re.IGNORECASE,
        ),
        "it contains prompt-injection instructions",
    ),
)


@dataclass(frozen=True)
class SkillSpec:
    """Immutable representation of a saved skill."""

    slug: str
    name: str
    description: str
    steps: str
    path: Path
    updated_at: float = 0.0


def slug_of(name: str) -> str:
    """Convert a skill name to a safe folder slug (`a-z`, `0-9`, `-`, max 48 chars)."""
    norm = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", norm.lower()).strip("-")[:48].rstrip("-")
    return slug


def _one_line(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def redact_secrets(text: str) -> str:
    """Scrub API keys, tokens, and card-like numbers before persisting a skill."""
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def check_skill_safety(text: str) -> Tuple[bool, str]:
    """Validate skill text against ASTRA's SKILL_RULES. Returns `(safe, reason)`."""
    body = str(text or "")
    for pat, reason in _SKILL_SAFETY_RULES:
        if pat.search(body):
            return False, f"That skill cannot be saved: {reason}."
    return True, ""


def _is_bad_name(name: str) -> bool:
    raw = str(name or "").strip()
    return not raw or raw.startswith(".") or "/" in raw or "\\" in raw or ".." in raw


def parse_skill_file(text: str, fallback: str = "") -> Tuple[str, str, str]:
    """Parse `SKILL.md` frontmatter and body into `(name, description, steps)`."""
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$", str(text or ""))
    head: dict[str, str] = {}
    if m:
        lines = m.group(1).splitlines()
        i = 0
        while i < len(lines):
            kv = re.match(r"^([a-z_-]+):\s*(.*)$", lines[i], re.IGNORECASE)
            if kv:
                val = kv.group(2).strip()
                if re.match(r"^[>|][-+]?$", val):
                    more: list[str] = []
                    while i + 1 < len(lines) and (re.match(r"^\s+\S", lines[i + 1]) or lines[i + 1].strip() == ""):
                        i += 1
                        more.append(lines[i].strip())
                    val = " ".join(more).strip()
                elif val.startswith('"') and val.endswith('"'):
                    try:
                        val = json.loads(val)
                    except Exception:
                        val = val[1:-1]
                elif val.startswith("'") and val.endswith("'"):
                    val = val[1:-1].replace("''", "'")
                head[kv.group(1).lower()] = str(val)
            i += 1
        steps = m.group(2).strip()
    else:
        steps = str(text or "").strip()

    name = _one_line(head.get("name") or fallback, MAX_NAME)
    desc = _one_line(head.get("description") or "", MAX_DESC)
    return name, desc, steps


def format_skill_text(name: str, description: str, steps: str) -> str:
    """Serialize a skill into ASTRA's `SKILL.md` format."""
    return (
        f"---\n"
        f"name: {json.dumps(_one_line(name, MAX_NAME))}\n"
        f"description: {json.dumps(_one_line(description, MAX_DESC))}\n"
        f"---\n\n"
        f"{str(steps).strip()}\n"
    )


class SkillStore:
    """Thread-safe persistent store for learned `SKILL.md` procedures."""

    def __init__(self, skills_dir: Optional[Path] = None) -> None:
        self._dir = Path(skills_dir) if skills_dir is not None else _DEFAULT_SKILLS_DIR
        self._lock = threading.Lock()

    @property
    def skills_dir(self) -> Path:
        return self._dir

    def _file_of(self, slug: str) -> Path:
        return self._dir / slug / "SKILL.md"

    def list_skills(self) -> List[SkillSpec]:
        """Return saved skills sorted newest-updated first, capped at `MAX_SKILLS`."""
        with self._lock:
            if not self._dir.exists():
                return []
            out: List[SkillSpec] = []
            for entry in self._dir.iterdir():
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                skill_file = entry / "SKILL.md"
                if not skill_file.is_file():
                    continue
                try:
                    st = skill_file.stat()
                    name, desc, steps = parse_skill_file(
                        skill_file.read_text(encoding="utf-8"),
                        fallback=entry.name,
                    )
                    out.append(
                        SkillSpec(
                            slug=entry.name,
                            name=name,
                            description=desc,
                            steps=steps,
                            path=skill_file,
                            updated_at=st.st_mtime,
                        )
                    )
                except Exception:
                    continue
            out.sort(key=lambda s: s.updated_at, reverse=True)
            return out[:MAX_SKILLS]

    def read_skill(self, name: str) -> Optional[SkillSpec]:
        """Read a skill by exact name or slug; returns `None` if not found."""
        if _is_bad_name(name):
            return None
        slug = slug_of(name)
        if not slug:
            return None
        with self._lock:
            skill_file = self._file_of(slug)
            if not skill_file.is_file():
                # Fuzzy fallback on stored names
                for sp in self._iter_unlocked():
                    if sp.slug == slug or sp.name.lower() == str(name).strip().lower():
                        return sp
                return None
            st = skill_file.stat()
            sname, desc, steps = parse_skill_file(skill_file.read_text(encoding="utf-8"), fallback=slug)
            return SkillSpec(slug=slug, name=sname, description=desc, steps=steps, path=skill_file, updated_at=st.st_mtime)

    def _iter_unlocked(self) -> List[SkillSpec]:
        if not self._dir.exists():
            return []
        out: List[SkillSpec] = []
        for entry in self._dir.iterdir():
            sf = entry / "SKILL.md"
            if entry.is_dir() and not entry.name.startswith(".") and sf.is_file():
                try:
                    st = sf.stat()
                    sname, desc, steps = parse_skill_file(sf.read_text(encoding="utf-8"), fallback=entry.name)
                    out.append(SkillSpec(slug=entry.name, name=sname, description=desc, steps=steps, path=sf, updated_at=st.st_mtime))
                except Exception:
                    continue
        return out

    def save_skill(self, name: str, description: str, steps: str) -> Tuple[SkillSpec, bool]:
        """Create or update a skill atomically. Returns `(SkillSpec, created)`."""
        slug = slug_of(name)
        if not slug:
            raise ValueError('A skill needs a short name, like "export-figma-frames".')
        clean_name = _one_line(redact_secrets(name), MAX_NAME)
        clean_desc = _one_line(redact_secrets(description), MAX_DESC)
        clean_steps = redact_secrets(str(steps or "")).replace("\\n", "\n").strip()

        if not clean_desc:
            raise ValueError("A skill needs a one-line description saying when to use it.")
        if not clean_steps:
            raise ValueError("A skill needs its numbered steps.")
        if len(clean_steps) > MAX_STEPS:
            raise ValueError(f"Keep a skill's steps under {MAX_STEPS} characters.")

        safe, reason = check_skill_safety(f"{clean_name}\n{clean_desc}\n{clean_steps}")
        if not safe:
            raise ValueError(reason)

        with self._lock:
            target = self._file_of(slug)
            existed = target.is_file()
            if not existed and len(self._iter_unlocked()) >= MAX_SKILLS:
                raise ValueError(f"Already at the maximum of {MAX_SKILLS} skills; forget one first.")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f"SKILL.md.{os.getpid()}.tmp")
            tmp.write_text(format_skill_text(clean_name, clean_desc, clean_steps), encoding="utf-8")
            os.replace(tmp, target)
            st = target.stat()
            return (
                SkillSpec(
                    slug=slug,
                    name=clean_name,
                    description=clean_desc,
                    steps=clean_steps,
                    path=target,
                    updated_at=st.st_mtime,
                ),
                not existed,
            )

    def delete_skill(self, name: str) -> Optional[SkillSpec]:
        """Delete a skill folder by name or slug; returns removed `SkillSpec` or `None`."""
        spec = self.read_skill(name)
        if spec is None:
            return None
        with self._lock:
            shutil.rmtree(spec.path.parent, ignore_errors=True)
        return spec

    def skill_index(self) -> str:
        """One-line-per-skill index for injection into the live system prompt."""
        skills = self.list_skills()
        return "\n".join(f"- {s.slug}: {s.description}" for s in skills)


_default_store: Optional[SkillStore] = None


def get_skill_store() -> SkillStore:
    """Return the process-wide default `SkillStore`."""
    global _default_store
    if _default_store is None:
        _default_store = SkillStore()
    return _default_store
