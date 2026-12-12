"""Settings and on-disk layout for Skein.

Everything Skein keeps between runs lives under one home directory
(``~/.skein`` by default, override with ``SKEIN_HOME``). Skein used to be called
aqua: a ``~/.aqua`` folder from back then is moved to ``~/.skein`` the first time it runs,
and the old ``AQUA_*`` environment variables still work.

    ~/.skein/
        config.json      optional overrides for the fields of Config
        memories/
            MEMORY.md    the agent's own notes (environment, projects, lessons)
            USER.md      what the agent knows about you
        skills/<name>/SKILL.md
        sessions/<id>.json
        SOUL.md          optional: your own instructions for how Skein should behave
        gateway.json     Telegram and Discord connections (bot tokens; readable by you only)
        schedules.json   scheduled tasks
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_OLLAMA_MODEL = "qwen3:8b"
SOUL_LIMIT = 4000


def env(name: str) -> str | None:
    """SKEIN_<name>, or AQUA_<name> from before the rename."""
    return os.environ.get(f"SKEIN_{name}") or os.environ.get(f"AQUA_{name}")


def skein_home() -> Path:
    if custom := env("HOME"):
        return Path(custom).expanduser()
    home = Path.home() / ".skein"
    old = Path.home() / ".aqua"
    if not home.exists() and old.is_dir():
        try:
            old.rename(home)  # bring over memory, skills and chats from when it was called aqua
        except OSError:
            return old  # in use (another copy is running): keep using it for now
    return home


@dataclass
class Config:
    # "anthropic" (Claude, needs an API key), "ollama" (free, runs on your machine)
    # or "skein" (the Skein model on Skein Cloud, with a Skein key)
    provider: str = "anthropic"
    model: str = DEFAULT_MODEL
    # low | medium | high | xhigh | max. Opus 5.5 defaults to medium on the API;
    # agentic work benefits from more, so Skein sets high explicitly.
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
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    ollama_host: str = "http://localhost:11434"
    # Context window to ask Ollama for. Bigger remembers more of the conversation
    # but needs more memory (RAM or graphics card).
    ollama_num_ctx: int = 16384
    # Skein Cloud's address (empty: the built-in one) and whether Claude comes from your
    # Skein plan instead of your own Anthropic account.
    skein_cloud: str = ""
    claude_from_plan: bool = False
    # Train your own model again by itself, at night, once you've liked enough new answers
    # (see auto_train.py).
    auto_train: bool = False
    # Helper agents (Claude Code, Codex, Antigravity, Gemini CLI): the longest one
    # job may take, in seconds, and optional per-helper settings, e.g.
    # {"claude": {"args": ["--model", "sonnet"]}, "chatgpt": {"command": "C:/tools/codex.exe"}}
    team_timeout: int = 1800
    team: dict = field(default_factory=dict)
    # The folder the app window last worked in (empty: your home folder).
    ui_cwd: str = ""
    # Safe folders: full paths the file tools are kept inside (empty: no limit). Shell commands
    # and helpers that reach outside them ask first. ~/.skein is always allowed.
    # See skein/tools/safe_folders.py.
    safe_folders: list = field(default_factory=list)
    # How Skein talks: default, concise, friendly, teacher, technical, creative or playful.
    # Your own instructions go in ~/.skein/SOUL.md. Both apply from the next new chat.
    personality: str = "default"
    # Groups of tools to switch off: shell, files, web, memory, skills, team, schedule, recall.
    disabled_tools: list = field(default_factory=list)
    # Your own slash commands: {"standup": "Summarise what I worked on yesterday"}.
    quick_commands: dict = field(default_factory=dict)
    # Look back over chats in the background to update memory and skills (see review.py).
    learning_reviews: bool = True
    review_every: int = 10
    # Voice messages from Telegram and Discord (see voice.py).
    voice_command: str = ""
    voice_model: str = "base"
    # Use the app from your phone over your Wi-Fi (or Tailscale). Off unless you switch it on in
    # Connections → Phone. Phones pair with a code; see skein/web/phone.py.
    phone_access: bool = False
    # The most Claude may cost in a calendar month, in US dollars (0: no limit). Skein warns at
    # 80% and stops before a request that would go over. See the Billing page.
    monthly_limit: float = 0
    # Look for a newer Skein when the app window starts and once a day (see updates.py).
    update_check: bool = True

    @property
    def home(self) -> Path:
        return skein_home()

    @property
    def memories_dir(self) -> Path:
        return self.home / "memories"

    @property
    def skills_dir(self) -> Path:
        return self.home / "skills"

    @property
    def sessions_dir(self) -> Path:
        return self.home / "sessions"

    @property
    def soul_path(self) -> Path:
        return self.home / "SOUL.md"

    def soul(self) -> str:
        try:
            return self.soul_path.read_text(encoding="utf-8").strip()[:SOUL_LIMIT]
        except OSError:
            return ""

    def tool_enabled(self, group: str) -> bool:
        return group not in (self.disabled_tools or [])

    def ensure_dirs(self) -> None:
        for d in (self.memories_dir, self.skills_dir, self.sessions_dir):
            d.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        path = skein_home() / "config.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            known = {f.name for f in fields(cls)}
            for key, value in data.items():
                if key in known:
                    setattr(cfg, key, value)
        if provider := env("PROVIDER"):
            cfg.provider = provider
        if model := env("MODEL"):
            cfg.set_model(model)
        if host := os.environ.get("OLLAMA_HOST"):
            cfg.ollama_host = host if "://" in host else f"http://{host}"
        return cfg

    @property
    def open_model(self) -> bool:
        """An open model (local, or the Skein model on Skein Cloud): Ollama's chat format,
        a small context window, no web tools and no Claude bill."""
        return self.provider in ("ollama", "skein")

    @property
    def active_model(self) -> str:
        if self.provider == "skein":
            return "skein"
        return self.ollama_model if self.provider == "ollama" else self.model

    def set_model(self, model: str) -> None:
        if self.provider == "skein":
            return  # Skein Cloud picks the model
        if self.provider == "ollama":
            self.ollama_model = model
        else:
            self.model = model

    def save_overrides(self, updates: dict) -> None:
        """Apply settings and remember them in config.json for next time."""
        known = {f.name for f in fields(self)}
        path = self.home / "config.json"
        data: dict = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except ValueError:
                data = {}
        for key, value in updates.items():
            if key in known:
                setattr(self, key, value)
                data[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def to_dict(self) -> dict:
        return asdict(self)
