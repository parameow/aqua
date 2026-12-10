"""Skills: reusable procedures the agent writes for itself.

A skill is a folder ``~/.skein/skills/<name>/`` holding a ``SKILL.md`` with a
short YAML-style front matter (name, description) and a markdown body. Only
the name and description go into the system prompt; the agent loads the full
body with the skill_view tool when a task calls for it.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .config import Config

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


@dataclass
class Skill:
    name: str
    description: str
    body: str
    path: Path


def parse_skill(text: str, path: Path) -> Skill:
    meta: dict[str, str] = {}
    body = text
    m = _FRONT_MATTER.match(text)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip().strip("\"'")
        body = m.group(2)
    return Skill(
        name=meta.get("name") or path.parent.name,
        description=meta.get("description", ""),
        body=body.strip(),
        path=path,
    )


def format_skill(name: str, description: str, body: str) -> str:
    description = " ".join(description.split())
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body.strip()}\n"


class SkillStore:
    def __init__(self, config: Config):
        self.root = config.skills_dir

    def _file(self, name: str) -> Path:
        if not NAME_RE.match(name):
            raise ValueError("Skill names use lowercase letters, digits and hyphens (max 64 chars)")
        return self.root / name / "SKILL.md"

    def list(self) -> list[Skill]:
        if not self.root.exists():
            return []
        skills = []
        for f in sorted(self.root.glob("*/SKILL.md")):
            try:
                skills.append(parse_skill(f.read_text(encoding="utf-8"), f))
            except OSError:
                continue
        return skills

    def get(self, name: str) -> Skill | None:
        f = self._file(name)
        return parse_skill(f.read_text(encoding="utf-8"), f) if f.exists() else None

    def save(self, name: str, description: str, body: str) -> tuple[Path, bool]:
        """Create or overwrite a skill. Returns (path, created)."""
        if not description.strip():
            raise ValueError("A skill needs a one-line description of when to use it")
        if not body.strip():
            raise ValueError("A skill needs a body with the steps")
        f = self._file(name)
        created = not f.exists()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(format_skill(name, description, body), encoding="utf-8")
        return f, created

    def delete(self, name: str) -> None:
        f = self._file(name)
        if not f.exists():
            raise ValueError(f"No skill named {name!r}")
        shutil.rmtree(f.parent)

    def render_index(self) -> str:
        skills = self.list()
        if not skills:
            return "(no skills yet)"
        return "\n".join(f"- {s.name}: {s.description}" for s in skills)
