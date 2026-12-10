"""Settings and on-disk layout for aqua.

Everything aqua keeps between runs lives under one home directory
(``~/.aqua`` by default, override with ``AQUA_HOME``):

    ~/.aqua/
        config.json      optional overrides for the fields of Config
        memories/
            MEMORY.md    the agent's own notes (environment, projects, lessons)
            USER.md      what the agent knows about you
        skills/<name>/SKILL.md
        sessions/<id>.json
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

DEFAULT_MODEL = "claude-opus-5-5"


def aqua_home() -> Path:
    return Path(os.environ.get("AQUA_HOME", Path.home() / ".aqua")).expanduser()


@dataclass
class Config:
    model: str = DEFAULT_MODEL
    # low | medium | high | xhigh | max. Opus 5.5 defaults to medium on the API;
    # agentic work benefits from more, so aqua sets high explicitly.
    effort: str = "high"
    max_tokens: int = 64000
    # "ask": confirm shell commands and file writes. "auto": run everything.
    approvals: str = "ask"
    show_thinking: bool = False
    web_tools: bool = True
    # Server-side compaction summarises old context when a session gets long.
    compaction: bool = True
    # Re-run a turn on Anthropic's recommended fallback model if Claude declines it.
    refusal_fallback: bool = True
    shell_timeout: int = 120
    memory_char_limit: int = 2200
    user_char_limit: int = 1375
    max_tool_output: int = 30000

    @property
    def home(self) -> Path:
        return aqua_home()

    @property
    def memories_dir(self) -> Path:
        return self.home / "memories"

    @property
    def skills_dir(self) -> Path:
        return self.home / "skills"

    @property
    def sessions_dir(self) -> Path:
        return self.home / "sessions"

    def ensure_dirs(self) -> None:
        for d in (self.memories_dir, self.skills_dir, self.sessions_dir):
            d.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        path = aqua_home() / "config.json"
        if path.exists():
            data = json.loads(path.read_text())
            known = {f.name for f in fields(cls)}
            for key, value in data.items():
                if key in known:
                    setattr(cfg, key, value)
        if model := os.environ.get("AQUA_MODEL"):
            cfg.model = model
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)
