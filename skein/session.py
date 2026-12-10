"""Saves conversations to disk so they can be resumed."""

from __future__ import annotations

import datetime
import json
import os
import re
import secrets
from pathlib import Path
from typing import Any

from .config import Config

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")


def dump_block(block: Any) -> dict:
    """Serialize a response content block the way the SDK sends it back to the API."""
    if isinstance(block, dict):
        return block
    if hasattr(block, "to_dict"):  # blocks from the Ollama backend
        return block.to_dict()
    return block.model_dump(
        mode="json",
        by_alias=True,
        exclude_unset=True,
        exclude=getattr(block, "__api_exclude__", None),
    )


_FOLDER_LINE = re.compile(r"^- Working directory: (.+)$", re.MULTILINE)


def folder_from_prompt(system: str) -> str:
    """The working folder written into a session's system prompt (older chats didn't store it)."""
    m = _FOLDER_LINE.search(system or "")
    return m.group(1).strip() if m else ""


# Text the app adds to a user message for the model, e.g. that the user undid a change.
NOTE_PREFIX = "(Note from the app: "


def is_note(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "text" and str(block.get("text", "")).startswith(NOTE_PREFIX)


def user_text(content: Any) -> str | None:
    """The words of a message the user typed (None for tool results)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list) and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    ):
        return "\n".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text" and not is_note(b)
        )
    return None


class Session:
    def __init__(self, config: Config, session_id: str | None = None):
        self.config = config
        self.id = session_id or (
            datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        )
        self.messages: list[dict] = []
        self.container_id: str | None = None
        self.title: str = ""
        # The system prompt is frozen for the life of a session (including
        # resumes): changing it would invalidate the cache and the history.
        self.system: str = ""
        # Seconds each tool call took, by tool_use id (shown in the app window).
        self.tool_times: dict[str, float] = {}
        # The folder this chat works in. Each chat keeps its own.
        self.cwd: str = ""
        # Reasoning a local model showed, by the index of its assistant message.
        # (Claude's reasoning is kept in its own blocks.)
        self.thinking: dict[str, str] = {}
        # Where the chat happens: "" (the app or terminal), "telegram", "discord" or "schedule".
        self.source: str = ""
        # Which model wrote each assistant message ("ollama:qwen3:8b"), by message index.
        self.authors: dict[str, str] = {}
        # The user's thumbs up (1) or down (-1) on a reply, by message index.
        self.ratings: dict[str, int] = {}
        # The checklist the model keeps for long jobs (the todo tool).
        self.todos: list[dict] = []
        # Turns and tool calls since the last background review (see review.py).
        self.review: dict[str, int] = {}

    @property
    def path(self) -> Path:
        return self.config.sessions_dir / f"{self.id}.json"

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "id": self.id,
            "title": self.title,
            "model": self.config.active_model,
            "provider": self.config.provider,
            "cwd": self.cwd,
            "container_id": self.container_id,
            "system": self.system,
            "messages": self.messages,
            "tool_times": self.tool_times,
            "thinking": self.thinking,
            "source": self.source,
            "authors": self.authors,
            "ratings": self.ratings,
            "todos": self.todos,
            "review": self.review,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    @classmethod
    def load(cls, config: Config, session_id: str) -> "Session":
        path = config.sessions_dir / f"{session_id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        s = cls(config, data["id"])
        s.messages = data.get("messages", [])
        s.container_id = data.get("container_id")
        s.title = data.get("title", "")
        s.system = data.get("system", "")
        s.tool_times = data.get("tool_times") or {}
        s.thinking = data.get("thinking") or {}
        s.source = data.get("source") or ""
        s.authors = data.get("authors") or {}
        s.ratings = data.get("ratings") or {}
        s.todos = data.get("todos") or []
        s.review = data.get("review") or {}
        s.cwd = data.get("cwd") or folder_from_prompt(s.system)
        return s

    def drop_from(self, index: int) -> None:
        """Remove messages from index on, and what was kept about them."""
        del self.messages[index:]
        keep = lambda d: {k: v for k, v in d.items() if k.isdigit() and int(k) < index}  # noqa: E731
        self.thinking = keep(self.thinking)
        self.authors = keep(self.authors)
        self.ratings = keep(self.ratings)

    @staticmethod
    def file_for(config: Config, session_id: str) -> Path:
        """The saved file of an existing session. Raises ValueError if there is none."""
        if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
            raise ValueError("no such session")
        path = config.sessions_dir / f"{session_id}.json"
        if not path.is_file():
            raise ValueError("no such session")
        return path

    @classmethod
    def rename(cls, config: Config, session_id: str, title: str) -> str:
        """Give a saved session a new title. Keeps its place in the recent list."""
        title = " ".join(str(title).split())[:120]
        if not title:
            raise ValueError("The title is empty")
        path = cls.file_for(config, session_id)
        stat = path.stat()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["title"] = title
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        os.utime(path, (stat.st_atime, stat.st_mtime))
        return title

    @classmethod
    def delete(cls, config: Config, session_id: str) -> None:
        cls.file_for(config, session_id).unlink()

    @staticmethod
    def list_ids(config: Config) -> list[str]:
        """Session ids, newest first."""
        if not config.sessions_dir.exists():
            return []
        files = sorted(config.sessions_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [f.stem for f in files]
