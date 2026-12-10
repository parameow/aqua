"""Saves conversations to disk so they can be resumed."""

from __future__ import annotations

import datetime
import json
import secrets
from pathlib import Path
from typing import Any

from .config import Config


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

    @property
    def path(self) -> Path:
        return self.config.sessions_dir / f"{self.id}.json"

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "id": self.id,
            "title": self.title,
            "model": self.config.model,
            "container_id": self.container_id,
            "system": self.system,
            "messages": self.messages,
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
        return s

    @staticmethod
    def list_ids(config: Config) -> list[str]:
        """Session ids, newest first."""
        if not config.sessions_dir.exists():
            return []
        files = sorted(config.sessions_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [f.stem for f in files]
