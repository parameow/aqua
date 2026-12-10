"""Persistent memory: two small, curated notebooks the agent maintains itself.

MEMORY.md holds the agent's notes about the environment, projects and lessons
learned; USER.md holds what it knows about the user. Both are loaded into the
system prompt when a session starts. Writes during a session go to disk
straight away but only show up in the prompt from the next session, which
keeps the prompt prefix stable for caching.
"""

from __future__ import annotations

from pathlib import Path

from .config import Config

SEPARATOR = "\n§\n"
TARGETS = ("memory", "user")


class MemoryStore:
    def __init__(self, config: Config):
        self.config = config

    def _path(self, target: str) -> Path:
        if target not in TARGETS:
            raise ValueError(f"target must be one of {TARGETS}")
        return self.config.memories_dir / ("MEMORY.md" if target == "memory" else "USER.md")

    def _limit(self, target: str) -> int:
        return self.config.memory_char_limit if target == "memory" else self.config.user_char_limit

    def entries(self, target: str) -> list[str]:
        path = self._path(target)
        if not path.exists():
            return []
        text = path.read_text(encoding="utf-8").strip()
        return [e.strip() for e in text.split(SEPARATOR) if e.strip()] if text else []

    def _save(self, target: str, entries: list[str]) -> None:
        path = self._path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SEPARATOR.join(entries) + ("\n" if entries else ""), encoding="utf-8")

    def usage(self, target: str) -> str:
        used = len(SEPARATOR.join(self.entries(target)))
        return f"{used}/{self._limit(target)} chars"

    def _check_size(self, target: str, entries: list[str]) -> None:
        size = len(SEPARATOR.join(entries))
        if size > self._limit(target):
            raise ValueError(
                f"{target} would be {size} chars, over its {self._limit(target)} limit. "
                "Merge or remove less useful entries first, then try again."
            )

    def _find(self, entries: list[str], old_text: str) -> int:
        matches = [i for i, e in enumerate(entries) if old_text in e]
        if not matches:
            raise ValueError(f"No entry contains {old_text!r}")
        if len(matches) > 1:
            raise ValueError(f"{len(matches)} entries contain {old_text!r}; use a longer, unique snippet")
        return matches[0]

    def add(self, target: str, content: str) -> str:
        content = content.strip()
        if not content:
            raise ValueError("content is empty")
        entries = self.entries(target)
        if content in entries:
            return f"Already saved. {target}: {self.usage(target)}"
        entries.append(content)
        self._check_size(target, entries)
        self._save(target, entries)
        return f"Saved to {target}. {target}: {self.usage(target)}"

    def replace(self, target: str, old_text: str, content: str) -> str:
        entries = self.entries(target)
        i = self._find(entries, old_text)
        entries[i] = content.strip()
        self._check_size(target, entries)
        self._save(target, entries)
        return f"Updated {target}. {target}: {self.usage(target)}"

    def remove(self, target: str, old_text: str) -> str:
        entries = self.entries(target)
        i = self._find(entries, old_text)
        del entries[i]
        self._save(target, entries)
        return f"Removed from {target}. {target}: {self.usage(target)}"

    def remove_entry(self, target: str, entry: str) -> str:
        """Remove the entry whose text is exactly `entry` (used by the app window)."""
        entries = self.entries(target)
        if entry.strip() not in entries:
            raise ValueError("That memory no longer exists")
        entries.remove(entry.strip())
        self._save(target, entries)
        return f"Removed from {target}. {target}: {self.usage(target)}"

    def update_entry(self, target: str, entry: str, content: str) -> str:
        """Replace the entry whose text is exactly `entry` (used by the app window)."""
        entries = self.entries(target)
        old, new = entry.strip(), content.strip()
        if old not in entries:
            raise ValueError("That memory no longer exists")
        if not new:
            raise ValueError("The new text is empty. Delete the memory instead.")
        if new != old and new in entries:
            raise ValueError("That's already saved as another memory")
        entries[entries.index(old)] = new
        self._check_size(target, entries)
        self._save(target, entries)
        return f"Updated {target}. {target}: {self.usage(target)}"

    def render(self) -> str:
        """The memory section of the system prompt."""
        parts = []
        for target, title in (("user", "About the user (USER.md)"), ("memory", "Your notes (MEMORY.md)")):
            entries = self.entries(target)
            body = "\n".join(f"- {e}" for e in entries) if entries else "(empty)"
            parts.append(f"## {title} [{self.usage(target)}]\n{body}")
        return "\n\n".join(parts)
