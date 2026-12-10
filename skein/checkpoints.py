"""Undo for file changes: before Skein writes or edits a file, it keeps a copy of
how the file was, so a change can be put back with one click.

Copies live in ~/.skein/backups/<session id>/<tool call id>.json and are deleted
with their chat.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
from pathlib import Path

# Bigger files aren't copied (they can't be undone from the app).
MAX_BYTES = 5_000_000


class RevertError(Exception):
    """Why a change can't be put back, in words meant for the user."""


class Changed(RevertError):
    """The file changed again after Skein's edit."""


def _sha(data: bytes | None) -> str:
    return hashlib.sha256(data).hexdigest() if data is not None else ""


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


class Checkpoints:
    def __init__(self, home: Path, session_id: str):
        self.dir = home / "backups" / session_id

    def _file(self, tool_id: str) -> Path:
        safe = "".join(c for c in tool_id if c.isalnum() or c in "_-")[:100]
        if not safe:
            raise RevertError("That change has no saved copy")
        return self.dir / f"{safe}.json"

    def before(self, tool_id: str, path: Path) -> None:
        """Keep a copy of the file as it is now (or note that it doesn't exist yet)."""
        if not tool_id:
            return
        path = Path(path)
        existed = path.is_file()
        if existed and path.stat().st_size > MAX_BYTES:
            return
        data = _read(path) if existed else None
        if existed and data is None:
            return
        record = {
            "path": str(path),
            "existed": existed,
            "before": base64.b64encode(data).decode("ascii") if data is not None else None,
            "after": "",
            "reverted": False,
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        self._file(tool_id).write_text(json.dumps(record), encoding="utf-8")

    def after(self, tool_id: str, ok: bool) -> bool:
        """Record what the tool left behind. Returns whether the change can be undone."""
        f = self._file(tool_id) if tool_id else None
        if f is None or not f.is_file():
            return False
        record = json.loads(f.read_text(encoding="utf-8"))
        now = _read(Path(record["path"]))
        before = base64.b64decode(record["before"]) if record["before"] is not None else None
        if not ok or now == before:  # it failed, or nothing changed: nothing to undo
            f.unlink()
            return False
        record["after"] = _sha(now)
        f.write_text(json.dumps(record), encoding="utf-8")
        return True

    def get(self, tool_id: str) -> dict | None:
        f = self._file(tool_id)
        if not f.is_file():
            return None
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def states(self) -> dict[str, str]:
        """tool id -> "ready" or "reverted", for every change of this chat that has a copy."""
        out = {}
        if self.dir.is_dir():
            for f in self.dir.glob("*.json"):
                try:
                    record = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if record.get("after"):
                    out[f.stem] = "reverted" if record.get("reverted") else "ready"
        return out

    def revert(self, tool_id: str, force: bool = False) -> str:
        """Put the file back as it was before this change. Returns the file's path."""
        record = self.get(tool_id)
        if record is None or not record.get("after"):
            raise RevertError("There's no saved copy of this change")
        if record.get("reverted"):
            raise RevertError("This change was already undone")
        path = Path(record["path"])
        if not force and _sha(_read(path)) != record["after"]:
            raise Changed(
                f"{path.name} has changed since. Undoing will also throw away those later changes."
            )
        if record["existed"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(record["before"]))
        elif path.exists():
            path.unlink()
        record["reverted"] = True
        self._file(tool_id).write_text(json.dumps(record), encoding="utf-8")
        return str(path)

    def delete_all(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)
