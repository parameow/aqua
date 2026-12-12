"""The Skein app window: a small local web server plus a browser page.

`skein ui` starts the server on 127.0.0.1 and opens the page. The page talks to
the server over a JSON API and receives live updates (streamed text, tool
calls, approval requests) as server-sent events.

Security: the server only listens on 127.0.0.1, rejects requests whose Host
header isn't local (DNS rebinding), and every API call must carry a secret
token. Cross-site pages can't read the token or send the custom header, so
they can't drive the agent. Phone access (off by default) adds a second
listener with its own rules: see phone.py.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import datetime
import dataclasses
import hashlib
import json
import os
import re
import string
import queue
import secrets
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import __version__, team
from .. import auto_train, billing, cloud, doctor, documents, own_model, starter_skills, training
from .. import updates as skein_updates  # "updates" is a common parameter name here
from ..background import RESERVED_COMMANDS, Background
from ..config import SOUL_LIMIT, Config
from ..gateway.store import PLATFORMS
from ..prompt import PERSONALITIES
from ..schedule import parse_when, describe, next_run
from ..tools import TOOL_GROUPS, safe_folders
from ..display import display_items, export_filename, export_markdown, summarize_args, tool_meta
from ..errors import friendly_error
from ..ollama import OllamaError, list_models, normalize_host
from ..checkpoints import Changed, Checkpoints, RevertError
from . import phone
from .phone import Phones
from ..session import NOTE_PREFIX, Session, is_note, user_text

STATIC = Path(__file__).parent / "static"
# price: US dollars per million tokens [input, output, cache read, cache write].
CLAUDE_MODELS = [
    {"name": "claude-opus-5-5", "label": "Opus 5.5", "note": "Most capable",
     "price": billing.PRICES["claude-opus-5-5"], "context": 1_000_000},
    {"name": "claude-sonnet-5-5", "label": "Sonnet 5.5", "note": "Fast and capable, costs less",
     "price": billing.PRICES["claude-sonnet-5-5"], "context": 1_000_000},
    {"name": "claude-haiku-5-5", "label": "Haiku 5.5", "note": "Fastest, lowest cost",
     "price": billing.PRICES["claude-haiku-5-5"], "context": 1_000_000},
]
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_IMAGES = 8
MAX_IMAGE_BYTES = 5_000_000
MAX_CHAT_BODY = 30_000_000  # a message with pictures (base64 makes them a third bigger)
MAX_PREVIEW_BYTES = 300_000
# What "Open" may launch with the computer's default app: documents and pictures, never programs.
OPENABLE = {
    ".html", ".htm", ".pdf", ".txt", ".md", ".csv", ".json", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".svg", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".mp3", ".mp4", ".wav", ".log",
}
# What the page may keep in ~/.skein/ui-state.json (instead of one browser's storage).
UI_KEYS = {"pins": list, "tabs": list, "drafts": dict, "recent_folders": list,
           "archived": list, "projects": dict}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_DIR_ENTRIES = 500
DEFAULT_PORT = 8642
# Files a user may override in ~/.skein/brand/ to rebrand the app window.
BRAND_FILES = {"brand.css", "brand.js", "logo.svg", "favicon.png"}
# Fixed types: on Windows, Python's mimetypes reads the registry, which can map
# .js to text/plain and break the page.
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
}


class Busy(Exception):
    pass


class Bus:
    """Fan-out of live events to every open page."""

    def __init__(self) -> None:
        self._subs: set[queue.Queue] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def emit(self, type: str, **data) -> None:
        msg = json.dumps({"type": type, **data})
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            q.put(msg)


class WebUI:
    """The agent's UI, forwarding everything to the page."""

    # The system prompt tells the model its markdown is rendered here.
    surface = "app"
    # Live output of one step sent to the page at most (the full output arrives at the end).
    MAX_LIVE = 200_000

    def __init__(self, app: "App"):
        self.app = app
        self.bus = app.bus
        self.stop = threading.Event()
        self.pending: dict[str, dict] = {}
        self.questions: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._tool_started = 0.0
        self._out_lock = threading.Lock()
        self._outs: dict[str, dict] = {}     # each running step's output not yet sent
        self._started: dict[str, float] = {}  # when each running step started
        self._out_id = ""  # the step the output belongs to (the latest one started)
        self._out_last = 0.0
        self._out_timer: threading.Timer | None = None

    def cancelled(self) -> bool:
        return self.stop.is_set()

    def _check(self) -> None:
        if self.stop.is_set():
            raise KeyboardInterrupt

    def text(self, delta: str) -> None:
        self._check()
        self.bus.emit("text", delta=delta)

    def thinking(self, delta: str) -> None:
        self._check()
        self.bus.emit("thinking", delta=delta)

    def block_end(self) -> None:
        self.bus.emit("block_end")

    def tool_call(self, name: str, args: dict) -> None:
        self._check()
        tool_id = self.app.agent.current_tool_id
        self._tool_started = time.monotonic()
        with self._out_lock:
            self._started[tool_id] = self._tool_started
            self._out_id = tool_id
            self._outs[tool_id] = {"out": [], "sent": 0}
        self.bus.emit("tool_call", id=tool_id, name=name,
                      summary=summarize_args(name, args), meta=tool_meta(name, args))

    def tool_progress(self, text: str) -> None:
        """Output from the running step, passed on in small batches (at most ten a second)."""
        self.tool_progress_for(self._out_id, text)

    def tool_progress_for(self, tool_id: str, text: str) -> None:
        """Output from one of the steps running now (helpers can run side by side)."""
        with self._out_lock:
            buf = self._outs.setdefault(tool_id, {"out": [], "sent": 0})
            if buf["sent"] >= self.MAX_LIVE:
                return
            buf["out"].append(text)
            now = time.monotonic()
            if now - self._out_last >= 0.1:
                self._flush_locked()
            elif self._out_timer is None:
                self._out_timer = threading.Timer(0.1, self._flush)
                self._out_timer.daemon = True
                self._out_timer.start()

    def _flush(self) -> None:
        with self._out_lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        if self._out_timer is not None:
            self._out_timer.cancel()
            self._out_timer = None
        self._out_last = time.monotonic()
        for tool_id, buf in self._outs.items():
            if not buf["out"]:
                continue
            chunk = "".join(buf["out"])[: self.MAX_LIVE - buf["sent"]]
            buf["out"] = []
            buf["sent"] += len(chunk)
            self.bus.emit("tool_output", id=tool_id, delta=chunk)

    def tool_result(self, name: str, output: str, is_error: bool) -> None:
        self._flush()
        agent = self.app.agent
        with self._out_lock:
            started = self._started.pop(agent.last_tool_id, self._tool_started)
            self._outs.pop(agent.last_tool_id, None)
        elapsed = round(time.monotonic() - started, 2) if started else None
        self.bus.emit("tool_result", id=agent.last_tool_id, name=name, output=output[:20000],
                      is_error=is_error, elapsed=elapsed, undo="ready" if agent.last_undoable else None)
        self._check()

    def server_tool(self, name: str, args: dict) -> None:
        self.bus.emit("web", name=name, summary=summarize_args(name, args))

    def notice(self, message: str) -> None:
        self.bus.emit("notice", message=message)

    def learned(self, what: str) -> None:
        """A background review changed memory or skills."""
        self.bus.emit("learned", text=what)

    def approve(self, description: str) -> bool:
        approval_id = secrets.token_hex(4)
        done = threading.Event()
        with self._lock:
            self.pending[approval_id] = {"id": approval_id, "description": description, "event": done, "decision": None}
        self.bus.emit("approval", id=approval_id, description=description)
        try:
            while not done.wait(0.2):
                self._check()
        finally:
            with self._lock:
                entry = self.pending.pop(approval_id, None)
        decision = (entry or {}).get("decision") or "deny"
        self.bus.emit("approval_resolved", id=approval_id, decision=decision)
        if decision == "always":
            self.app.config.approvals = "auto"
            self.bus.emit("settings")
        return decision in ("allow", "always")

    def resolve(self, approval_id: str, decision: str) -> bool:
        with self._lock:
            entry = self.pending.get(approval_id)
            if entry is None:
                return False
            entry["decision"] = decision
            entry["event"].set()
        return True

    def ask(self, question: str, choices: list) -> str | None:
        qid = secrets.token_hex(4)
        done = threading.Event()
        with self._lock:
            self.questions[qid] = {"id": qid, "question": question, "choices": list(choices),
                                   "event": done, "answer": None}
        self.bus.emit("question", id=qid, question=question, choices=list(choices))
        try:
            while not done.wait(0.2):
                self._check()
        finally:
            with self._lock:
                entry = self.questions.pop(qid, None)
            answer = (entry or {}).get("answer")
            self.bus.emit("question_answered", id=qid, answer=answer)
        return answer

    def answer(self, qid: str, answer: str) -> bool:
        with self._lock:
            entry = self.questions.get(qid)
            if entry is None:
                return False
            entry["answer"] = answer
            entry["event"].set()
        return True

    def question_list(self) -> list[dict]:
        with self._lock:
            return [{"id": e["id"], "question": e["question"], "choices": e["choices"]} for e in self.questions.values()]

    def pending_list(self) -> list[dict]:
        with self._lock:
            return [{"id": e["id"], "description": e["description"]} for e in self.pending.values()]


class App:
    def __init__(self, config: Config, cwd: Path):
        self.config = config
        self.cwd = cwd
        self.bus = Bus()
        self.ui = WebUI(self)
        self._client = None
        self._lock = threading.Lock()
        self.running = False
        self._session_cache: dict[str, tuple] = {}
        self._voice_installing = False
        # Making or training your own model (one job at a time).
        self._model_job = ""
        self._model_log: list[str] = []
        self._model_progress: dict = {}
        self._hardware_kind = ""  # found the first time the app checks whether to train by itself
        self._auto_stop = threading.Event()
        # Things to tell the model with the next message (e.g. "the user undid a change").
        self.pending_notes: list[str] = []
        self.agent = self._make_agent()
        # Telegram, Discord and scheduled tasks. main() starts it; tests start it themselves.
        self.background = Background(config, emit=self.bus.emit)
        # Phones paired to use the app over Wi-Fi; main() sets up the listener (self.phone).
        self.phones = Phones(config.home)
        self.phone: PhoneAccess | None = None

    def _client_for(self):
        if self.config.open_model:
            return None
        if self._client is None:
            self._client = cloud.claude_client(self.config)
        return self._client

    def _make_agent(self, session: Session | None = None):
        from ..agent import Agent

        return Agent(self.config, self._client_for(), self.ui, cwd=self.cwd, session=session)

    # -- actions ----------------------------------------------------------------

    def start_turn(self, text: str, images: list[dict] | None = None, notes: list[str] | None = None) -> None:
        with self._lock:
            if self.running:
                raise Busy()
            self.running = True
            notes = [*(notes or []), *self.pending_notes]
            self.pending_notes = []
        self.ui.stop.clear()
        threading.Thread(target=self._turn, args=(text, images or [], notes), daemon=True).start()

    def _turn(self, text: str, images: list[dict], notes: list[str]) -> None:
        self.bus.emit("turn_start", text=text, images=len(images))
        error = None
        try:
            self.agent.run(text, images=images, notes=notes)
        except KeyboardInterrupt:
            self.bus.emit("notice", message="Stopped.")
        except Exception as e:  # noqa: BLE001 - every failure must reach the page
            explained = friendly_error(e, self.config.active_model)
            error = explained[0] if explained else f"Something went wrong: {type(e).__name__}: {e}"
        finally:
            with self._lock:
                self.running = False
            self.bus.emit("turn_end", error=error, usage=dict(self.agent.usage), context=self.agent.context_tokens)

    def stop(self) -> None:
        self.ui.stop.set()

    def new_session(self, session: Session | None = None) -> None:
        with self._lock:
            if self.running:
                raise Busy()
            self.agent = self._make_agent(session)
            self.pending_notes = []

    def set_cwd(self, path: str) -> Path:
        """Work in another folder. Starts a new chat there (the folder is part of the prompt)."""
        folder = Path(os.path.expanduser(str(path or ""))).resolve()
        if not folder.is_dir():
            raise ValueError(f"Not a folder: {folder}")
        with self._lock:
            if self.running:
                raise Busy()
            self.cwd = folder
            self.agent = self._make_agent()
        self.config.save_overrides({"ui_cwd": str(folder)})
        return folder

    def retry(self, text: str | None = None, index: int | None = None) -> None:
        """Run a message of yours again (the latest, or the one at index), optionally edited,
        dropping everything that came after it."""
        with self._lock:
            if self.running:
                raise Busy()
            messages = self.agent.session.messages
            if index is None:
                idx = next((i for i in range(len(messages) - 1, -1, -1)
                            if messages[i].get("role") == "user" and user_text(messages[i].get("content")) is not None), None)
            elif 0 <= index < len(messages) and messages[index].get("role") == "user" \
                    and user_text(messages[index].get("content")) is not None:
                idx = index
            else:
                raise ValueError("That message can't be edited")
            if idx is None:
                raise ValueError("There's no message to retry yet")
            content = messages[idx]["content"]
            blocks = content if isinstance(content, list) else []
            images = [{"media_type": b["source"]["media_type"], "data": b["source"]["data"]}
                      for b in blocks if b.get("type") == "image" and (b.get("source") or {}).get("type") == "base64"]
            notes = [b["text"][len(NOTE_PREFIX):].rstrip(")") for b in blocks if is_note(b)]
            new_text = user_text(content) if text is None else str(text).strip()
            if not new_text and not images:
                raise ValueError("The message is empty")
            self.agent.session.drop_from(idx)
            if idx == 0:
                self.agent.session.title = ""
            self.agent.session.save()
        self.start_turn(new_text or "", images, notes)

    def rate(self, session_id: str, index: int, value: int) -> int:
        """👍 (1), 👎 (-1) or neither (0) on a reply. Liked replies of local models become
        training examples (see skein/training.py)."""
        if value not in (-1, 0, 1):
            raise ValueError("value must be -1, 0 or 1")
        session = self.agent.session
        if session_id != session.id:
            return training.rate(self.config, session_id, index, value)
        if not (0 <= index < len(session.messages)) or session.messages[index].get("role") != "assistant":
            raise ValueError("no reply there")
        if value:
            session.ratings[str(index)] = value
        else:
            session.ratings.pop(str(index), None)
        session.save()
        return value

    def rename_session(self, session_id: str, title: str) -> str:
        title = Session.rename(self.config, session_id, title)
        if session_id == self.agent.session.id:
            self.agent.session.title = title
        return title

    def delete_session(self, session_id: str) -> bool:
        """Delete a saved chat. Returns True if it was the open one (a new chat replaces it)."""
        Session.file_for(self.config, session_id)
        active = session_id == self.agent.session.id
        if active:
            with self._lock:
                if self.running:
                    raise Busy()
        Session.delete(self.config, session_id)
        Checkpoints(self.config.home, session_id).delete_all()
        self._session_cache.pop(session_id, None)
        self.forget_in_ui_state(session_id)
        if active:
            self.new_session()
        return active

    # -- undo -------------------------------------------------------------------

    def revert(self, tool_id: str, force: bool = False) -> str:
        """Put a file back the way it was before one of this chat's steps changed it."""
        with self._lock:
            if self.running:
                raise Busy()
            path = self.agent.checkpoints.revert(tool_id, force=force)
            self.pending_notes.append(
                f"the user undid your change to {path}, so it is back to how it was before that step. "
                "Read it again before changing it."
            )
        return path

    # -- what the page keeps between visits --------------------------------------

    @property
    def ui_state_path(self) -> Path:
        return self.config.home / "ui-state.json"

    def ui_state(self) -> dict:
        try:
            data = json.loads(self.ui_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if k in UI_KEYS and isinstance(v, UI_KEYS[k])} if isinstance(data, dict) else {}

    def save_ui_state(self, updates: dict) -> dict:
        data = self.ui_state()
        for key, value in updates.items():
            if key not in UI_KEYS:
                raise ValueError(f"unknown setting {key}")
            if not isinstance(value, UI_KEYS[key]):
                raise ValueError(f"{key} has the wrong type")
            data[key] = value
        if len(json.dumps(data)) > 2_000_000:
            raise ValueError("too much to keep")
        tmp = self.ui_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.ui_state_path)
        return data

    def forget_in_ui_state(self, session_id: str) -> None:
        data = self.ui_state()
        if not data:
            return
        changed = False
        if session_id in data.get("projects", {}):
            del data["projects"][session_id]
            changed = True
        for key in ("pins", "tabs", "archived"):
            if session_id in data.get(key, []):
                data[key] = [x for x in data[key] if x != session_id]
                changed = True
        if session_id in data.get("drafts", {}):
            del data["drafts"][session_id]
            changed = True
        if changed:
            self.save_ui_state(data)

    # -- files the conversation mentions -----------------------------------------

    def resolve_path(self, path: str) -> Path:
        p = Path(os.path.expanduser(str(path or "").strip().strip("`'\"")))
        if not str(p) or str(p) == ".":
            raise ValueError("No file given")
        if not p.is_absolute():
            p = self.agent.cwd / p
        return p.resolve()

    def preview(self, path: str) -> dict:
        p = self.resolve_path(path)
        if not p.exists():
            raise FileNotFoundError(f"There's no file at {p}")
        info = {"path": str(p), "display": display_path(p), "name": p.name}
        if p.is_dir():
            names = sorted((e.name + ("/" if e.is_dir() else "") for e in p.iterdir()), key=str.lower)
            return {**info, "kind": "folder", "entries": names[:300], "more": max(0, len(names) - 300)}
        size = p.stat().st_size
        ext = p.suffix.lower()
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp"}.get(ext)
        if mime and size <= MAX_IMAGE_BYTES:
            import base64

            return {**info, "kind": "image", "size": size,
                    "data": f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")}
        with open(p, "rb") as f:
            head = f.read(MAX_PREVIEW_BYTES)
        if b"\0" in head[:8192]:
            return {**info, "kind": "binary", "size": size}
        return {**info, "kind": "text", "size": size, "text": head.decode("utf-8", "replace"),
                "truncated": size > MAX_PREVIEW_BYTES}

    def open_path(self, path: str, action: str) -> str:
        p = self.resolve_path(path)
        if not p.exists():
            raise FileNotFoundError(f"There's no file at {p}")
        if action == "open":
            if p.is_dir() or p.suffix.lower() not in OPENABLE:
                raise ValueError(f"{p.name} can't be opened from here. Use Show in folder instead.")
            target, select = p, False
        elif action == "reveal":
            target, select = p, p.is_file()
        else:
            raise ValueError("action must be open or reveal")
        _launch(target, select)
        return str(p)

    # -- search -------------------------------------------------------------------

    def search(self, query: str, limit: int = 30) -> list[dict]:
        """Chats whose messages mention the words, newest first, with the matching line."""
        q = " ".join(str(query or "").split()).lower()
        if len(q) < 2:
            return []
        out = []
        for sid in Session.list_ids(self.config):
            path = self.config.sessions_dir / f"{sid}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            hit = _find_in_messages(data.get("messages", []), q)
            if hit is None and q not in str(data.get("title", "")).lower():
                continue
            out.append({"id": sid, "title": data.get("title") or "Untitled", "match": hit or "",
                        "updated": path.stat().st_mtime})
            if len(out) >= limit:
                break
        return out

    def export(self, session_id: str | None = None) -> dict:
        if not session_id or session_id == self.agent.session.id:
            s = self.agent.session
            title, messages, model = s.title, s.messages, self.config.active_model
        else:
            s = Session.load(self.config, Session.file_for(self.config, session_id).stem)
            title, messages, model = s.title, s.messages, ""
        title = title or "Chat"
        return {"filename": export_filename(title), "markdown": export_markdown(title, messages, model=model)}

    def models(self) -> dict:
        try:
            ollama = {"available": True, "models": list_models(self.config.ollama_host, timeout=1.5), "error": None}
        except OllamaError as e:
            ollama = {"available": False, "models": [], "error": str(e)}
        ollama["host"] = normalize_host(self.config.ollama_host)
        return {"provider": self.config.provider, "model": self.config.active_model,
                "ollama": ollama, "claude": CLAUDE_MODELS}

    def update_settings(self, updates: dict) -> None:
        allowed = {}
        if "effort" in updates:
            if updates["effort"] not in EFFORTS:
                raise ValueError(f"effort must be one of {', '.join(EFFORTS)}")
            allowed["effort"] = updates["effort"]
        if "web_tools" in updates:
            if not isinstance(updates["web_tools"], bool):
                raise ValueError("web_tools must be true or false")
            allowed["web_tools"] = updates["web_tools"]
        if "ollama_num_ctx" in updates:
            ctx = updates["ollama_num_ctx"]
            if isinstance(ctx, bool) or not isinstance(ctx, int) or not 2048 <= ctx <= 262144:
                raise ValueError("ollama_num_ctx must be a whole number from 2048 to 262144")
            allowed["ollama_num_ctx"] = ctx
        if "ollama_host" in updates:
            host = str(updates["ollama_host"] or "").strip()
            if not host or any(c.isspace() for c in host) or (
                "://" in host and not host.startswith(("http://", "https://"))
            ):
                raise ValueError("ollama_host must look like http://localhost:11434")
            allowed["ollama_host"] = normalize_host(host)
        if updates.get("approvals") in ("ask", "auto"):
            allowed["approvals"] = updates["approvals"]
        if isinstance(updates.get("show_thinking"), bool):
            allowed["show_thinking"] = updates["show_thinking"]
        if "monthly_limit" in updates:
            limit = updates["monthly_limit"]
            if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 <= limit <= 100_000:
                raise ValueError("The monthly limit must be an amount from 0 (no limit) to 100000 dollars")
            allowed["monthly_limit"] = round(float(limit), 2)
        if isinstance(updates.get("learning_reviews"), bool):
            allowed["learning_reviews"] = updates["learning_reviews"]
        if isinstance(updates.get("update_check"), bool):
            allowed["update_check"] = updates["update_check"]
        if isinstance(updates.get("auto_train"), bool):
            allowed["auto_train"] = updates["auto_train"]
        if "personality" in updates:
            if updates["personality"] not in PERSONALITIES:
                raise ValueError(f"personality must be one of {', '.join(PERSONALITIES)}")
            allowed["personality"] = updates["personality"]
        if "disabled_tools" in updates:
            off = updates["disabled_tools"]
            if not isinstance(off, list) or any(g not in TOOL_GROUPS for g in off):
                raise ValueError(f"disabled_tools must list some of {', '.join(TOOL_GROUPS)}")
            allowed["disabled_tools"] = sorted(set(off))
        if "quick_commands" in updates:
            allowed["quick_commands"] = _check_quick_commands(updates["quick_commands"])
        if "safe_folders" in updates:
            allowed["safe_folders"] = _check_safe_folders(updates["safe_folders"], safe_folders.chosen(self.config))
        if "soul" in updates:
            soul = str(updates["soul"] or "").strip()
            if len(soul) > SOUL_LIMIT:
                raise ValueError(f"Keep your instructions under {SOUL_LIMIT} characters")
            if soul:
                self.config.soul_path.write_text(soul + "\n", encoding="utf-8")
            elif self.config.soul_path.exists():
                self.config.soul_path.unlink()
        restart = False
        if updates.get("provider") in ("anthropic", "ollama", "skein") and updates["provider"] != self.config.provider:
            allowed["provider"] = updates["provider"]
            restart = True
        if isinstance(updates.get("claude_from_plan"), bool) and updates["claude_from_plan"] != self.config.claude_from_plan:
            allowed["claude_from_plan"] = updates["claude_from_plan"]
            restart = True
        model = updates.get("model")
        if isinstance(model, str) and model.strip():
            provider = allowed.get("provider", self.config.provider)
            key = "ollama_model" if provider == "ollama" else "model"
            if model.strip() != getattr(self.config, key):
                allowed[key] = model.strip()
                restart = True
        if restart and self.running:
            raise Busy()
        self.config.save_overrides(allowed)
        if "claude_from_plan" in allowed:
            self._client = None  # Claude now comes from somewhere else
        backend = getattr(self.agent, "backend", None)
        if "ollama_host" in allowed and backend is not None and hasattr(backend, "host"):
            backend.host = allowed["ollama_host"]
        if restart:
            self.new_session()

    # -- Skein account ---------------------------------------------------------------

    def account_state(self) -> dict:
        return cloud.state(self.config)

    def account_action(self, body: dict) -> dict:
        if body.get("forget") is True:
            if self.running and cloud.using(self.config):
                raise Busy()
            cloud.forget_key(self.config)
            self._client = None
            if cloud.using(self.config):  # nothing to use it with any more
                self.config.save_overrides({"provider": "anthropic" if self.config.provider == "skein"
                                            else self.config.provider, "claude_from_plan": False})
                self.new_session()
            return self.account_state()
        key = cloud.check_key_text(body.get("key"))
        if cloud.base_url(self.config):
            try:
                cloud.usage(self.config, key)
            except cloud.CloudError as e:
                raise ValueError(str(e)) from None
        cloud.save_key(self.config, key)
        self._client = None
        return self.account_state()

    # -- Telegram, Discord and scheduled tasks ---------------------------------------

    def phone_state(self) -> dict:
        on = bool(self.phone and self.phone.on)
        state = {"available": self.phone is not None, "on": on, "error": self.phone.error if self.phone else "",
                 "port": self.phone.port if self.phone else 0, "phones": self.phones.list(), "addresses": []}
        if on:
            state["addresses"] = [{"url": f"http://{ip}:{self.phone.port}", "tailscale": phone.is_tailscale(ip)}
                                  for ip in phone.addresses()]
            state.update(self.phones.code())
        return state

    def phone_action(self, action: str, body: dict) -> dict:
        if self.phone is None:
            raise ValueError("Phone access isn't available in this copy of Skein.")
        if action == "enable":
            on = body.get("on") is True
            if on and not self.phone.start():
                raise ValueError(self.phone.error)
            if not on:
                self.phone.stop()
            self.config.phone_access = on
            self.config.save_overrides({"phone_access": on})
        elif action == "code":
            self.phones.code(fresh=True)
        elif action == "remove":
            if not self.phones.remove(str(body.get("id") or "")):
                raise ValueError("That phone isn't paired any more.")
        else:
            raise ValueError("Unknown phone action.")
        return self.phone_state()

    def billing_state(self) -> dict:
        def title_of(sid: str) -> str:
            if sid == self.agent.session.id:
                return self.agent.session.title
            try:
                data = json.loads(Session.file_for(self.config, sid).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return ""
            return data.get("title") or ""

        out = billing.summary(self.config, title_of)
        labels = {m["name"]: m["label"] for m in CLAUDE_MODELS}
        for m in out["models"]:
            m["label"] = labels.get(m["key"], m["key"])
        return out

    def gateway_state(self) -> dict:
        from .. import voice

        return {"active": self.background.active, **self.background.gateway.public(),
                "voice": voice.available(self.config), "voice_installing": self._voice_installing}

    def install_voice(self) -> None:
        """Install speech recognition in the background; the page hears when it's done."""
        from .. import voice

        if self._voice_installing or voice.available(self.config):
            return
        self._voice_installing = True
        self.bus.emit("gateway")

        def work() -> None:
            notes: list[str] = []
            ok = False
            try:
                ok = voice.install(notes.append)
            finally:
                self._voice_installing = False
                self.bus.emit("voice_installed", ok=ok, message=notes[-1] if notes else "")
                self.bus.emit("gateway")

        threading.Thread(target=work, name="skein-voice-install", daemon=True).start()

    # -- your own model ---------------------------------------------------------------

    def model_state(self) -> dict:
        state = {**own_model.status(self.config), "busy": self._model_job,
                 "log": self._model_log[-12:], "progress": self._model_progress}
        last = auto_train.load(self.config)
        state["auto"] = {
            "on": self.config.auto_train,
            "waiting": auto_train.wait_reason(self.config, state["examples"]["examples"], state["hardware_kind"],
                                              state["runs"], self._model_job),
            "last": {k: last[k] for k in ("tried", "ok", "result") if k in last},
        }
        return state

    def auto_train_tick(self, now=None) -> bool:
        """Start training by itself if it's time (see auto_train.py). True if it started."""
        if not self.config.auto_train or self._model_job or not self.background.active:
            return False  # off, busy, or another copy of Skein is the one that trains
        if not self._hardware_kind:
            self._hardware_kind = own_model.detect_hardware().kind
        lessons = len(training.collect(self.config).examples)
        if auto_train.wait_reason(self.config, lessons, self._hardware_kind, own_model.runs(self.config),
                                  self._model_job, now):
            return False
        self.model_action("train", {}, auto=lessons)
        return True

    def _auto_train_loop(self) -> None:
        while not self._auto_stop.wait(auto_train.CHECK_EVERY):
            try:
                self.auto_train_tick()
            except Exception:  # noqa: BLE001 - never let a check stop the app; try again later
                pass

    def model_action(self, action: str, body: dict, auto: int = 0) -> dict:
        """auto: training by itself, on this many lessons (see auto_train.py)."""
        if action == "use":
            name = str(body.get("name") or own_model.MODEL_NAME).strip()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,100}", name):
                raise ValueError("That isn't a model name")
            own_model.use(self.config, name)
            self.config.provider, self.config.ollama_model = "ollama", name
            self.bus.emit("settings")
            return self.model_state()
        if action not in ("make", "train"):
            raise ValueError("unknown action")
        if self._model_job:
            raise ValueError("Already working on your model. Wait for it to finish.")
        base = str(body.get("base") or "")
        if action == "train" and base and base not in own_model.BASES:
            raise ValueError("Pick one of the listed Qwen models")
        test = action == "train" and bool(body.get("test"))
        if action == "train" and not body.get("force") and not test:
            got = training.collect(self.config)
            if len(got.examples) < own_model.MIN_EXAMPLES:
                raise ValueError(f"You have {len(got.examples)} good examples; training needs at least "
                                 f"{own_model.MIN_EXAMPLES}. Give 👍 to good answers from your local model.")
        self._model_job, self._model_log, self._model_progress = ("test" if test else action), [], {}

        def say(line: str) -> None:
            self._model_log = (self._model_log + [line])[-200:]
            self.bus.emit("model_progress", line=line, progress=self._model_progress)

        def progress(data: dict) -> None:
            if data.get("stage") == "train":
                self._model_progress = {k: data.get(k) for k in ("step", "total", "loss", "eta")}

        def work() -> None:
            ok, message = False, ""
            try:
                if action == "make":
                    name = own_model.make_basic(self.config, str(body.get("from") or ""), own_model.MODEL_NAME, say)
                else:
                    name = own_model.train(self.config, own_model.TrainOptions(base="" if test else base, test=test),
                                           say, progress)
                ok = True
                message = f"“{name}” is ready in Ollama." if name else "Test passed: every step works on this computer."
            except own_model.ModelError as e:
                message = str(e)
            except Exception as e:  # noqa: BLE001 - report anything to the page
                message = f"{type(e).__name__}: {e}"
            finally:
                self._model_job = ""
                if auto:
                    message = ("Trained your model by itself on your newest lessons. " + message) if ok else \
                        ("Couldn't train your model by itself tonight; it'll try again tomorrow. " + message)
                    record = {"tried": datetime.datetime.now().isoformat(timespec="seconds"), "ok": ok, "result": message[:500]}
                    auto_train.save(self.config, **record, **({"examples": auto} if ok else {}))
                say(message)
                self.bus.emit("model_done", ok=ok, message=message)

        threading.Thread(target=work, name=f"skein-model-{action}", daemon=True).start()
        return self.model_state()

    def gateway_action(self, action: str, body: dict) -> dict:
        gw = self.background.gateway
        store = gw.store
        platform = str(body.get("platform") or "")
        if action in ("token", "remove", "reconnect", "forget") and platform not in PLATFORMS:
            raise ValueError("platform must be telegram or discord")
        if action == "token":
            token = "".join(str(body.get("token") or "").split())
            pattern = r"\d{5,}:[A-Za-z0-9_-]{30,}" if platform == "telegram" else r"[A-Za-z0-9._-]{50,}"
            if not re.fullmatch(pattern, token):
                where = "@BotFather in Telegram" if platform == "telegram" else "the Discord Developer Portal (Bot → Reset Token)"
                raise ValueError(f"That doesn't look like a {platform.title()} bot token. Copy it again from {where}.")
            store.set_token(platform, token)
        elif action == "remove":
            store.remove(platform)
        elif action == "allow":
            hit = store.approve(str(body.get("code") or ""))
            if hit is None:
                raise ValueError("No request with that code. It may have expired; ask them to message again.")
            gw.send_to(f"{hit['platform']}:{hit['chat_id']}",
                       "You're in! Talk to me like you would in the app. Send /help to see what I can do.")
        elif action == "deny":
            if not store.deny(str(body.get("code") or "")):
                raise ValueError("No request with that code.")
        elif action == "forget":
            if not store.forget(platform, str(body.get("user_id") or "")):
                raise ValueError("They weren't on the list.")
        elif action == "voice":
            self.install_voice()
        elif action != "reconnect":
            raise ValueError("unknown action")
        if action in ("token", "remove", "reconnect") and self.background.active:
            gw.restart(platform)
        self.bus.emit("gateway")
        return self.gateway_state()

    def schedules_state(self) -> dict:
        gw = self.background.gateway.public()
        targets = [{"value": "app", "label": "The app"}]
        for p in PLATFORMS:
            if gw["configured"].get(p) and gw["home"].get(p):
                targets.append({"value": p, "label": p.title()})
        return {"active": self.background.active, "jobs": self.background.schedules_public(), "targets": targets}

    def schedule_action(self, action: str, body: dict) -> dict:
        store = self.background.schedules
        job_id = str(body.get("id") or "")
        if action == "check":
            spec = parse_when(str(body.get("when") or ""))
            nxt = next_run(spec, datetime.datetime.now())
            return {"describe": describe(spec), "next_run": nxt.isoformat() if nxt else None}
        if action == "save":
            deliver = str(body.get("deliver") or "app")
            if deliver.split(":")[0] not in ("app", *PLATFORMS):
                raise ValueError("deliver must be app, telegram or discord")
            if job_id:
                job = store.get(job_id)
                if job is None:
                    raise ValueError("No such scheduled task")
                changes = {"name": " ".join(str(body.get("name") or job["name"]).split())[:80],
                           "prompt": str(body.get("prompt") or "").strip()[:4000], "deliver": deliver}
                if job.get("kind") == "summary":
                    changes["prompt"] = job["prompt"]
                if str(body.get("when") or "").strip() != job["when"]:
                    changes["when"] = str(body.get("when") or "")
                store.update(job_id, **changes)
            else:
                kind = str(body.get("kind") or "")
                if kind not in ("", "summary"):
                    raise ValueError("unknown kind of scheduled task")
                store.add(str(body.get("name") or ""), str(body.get("prompt") or ""), str(body.get("when") or ""),
                          deliver, kind=kind)
        elif action == "delete":
            if not store.delete(job_id):
                raise ValueError("No such scheduled task")
        elif action == "toggle":
            if store.update(job_id, enabled=bool(body.get("enabled"))) is None:
                raise ValueError("No such scheduled task")
        elif action == "run":
            if store.get(job_id) is None:
                raise ValueError("No such scheduled task")
            if not self.background.scheduler.run_now(job_id):
                raise ValueError("It's already running")
        else:
            raise ValueError("unknown action")
        self.bus.emit("schedules")
        return self.schedules_state()

    # -- state ------------------------------------------------------------------

    def sessions(self, limit: int = 300) -> list[dict]:
        out = []
        for sid in Session.list_ids(self.config)[:limit]:
            path = self.config.sessions_dir / f"{sid}.json"
            try:
                mtime = path.stat().st_mtime
                cached = self._session_cache.get(sid)
                if cached is None or cached[0] != mtime:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    first = next((m.get("content") for m in data.get("messages", [])
                                  if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
                    cached = (mtime, data.get("title") or "Untitled", " ".join(str(first).split())[:160],
                              data.get("source") or "")
                    self._session_cache[sid] = cached
                out.append({"id": sid, "title": cached[1], "snippet": cached[2], "updated": mtime,
                            "source": cached[3]})
            except (OSError, ValueError):
                continue
        return out

    def state(self) -> dict:
        agent = self.agent
        cfg = self.config
        limit = {"ollama": cfg.ollama_num_ctx, "skein": cloud.CONTEXT}.get(cfg.provider) or next(
            (m["context"] for m in CLAUDE_MODELS if m["name"] == cfg.model), None)
        return {
            "version": skein_updates.current_version(),
            "config": {
                "provider": cfg.provider,
                "claude_from_plan": cfg.claude_from_plan,
                "model": cfg.active_model,
                "claude_model": cfg.model,
                "ollama_model": cfg.ollama_model,
                "approvals": cfg.approvals,
                "show_thinking": cfg.show_thinking,
                "learning_reviews": cfg.learning_reviews,
                "monthly_limit": billing.limit_of(cfg),
                "update_check": cfg.update_check,
                "auto_train": cfg.auto_train,
                "effort": cfg.effort,
                "web_tools": cfg.web_tools,
                "ollama_host": cfg.ollama_host,
                "ollama_num_ctx": cfg.ollama_num_ctx,
                "personality": cfg.personality,
                "disabled_tools": list(cfg.disabled_tools or []),
                "quick_commands": dict(cfg.quick_commands or {}),
                "safe_folders": safe_folders.chosen(cfg),
                "soul": cfg.soul(),
            },
            # Skein's own folder (always allowed), and whether this chat's folder is a safe one.
            "skein_home": display_path(cfg.home),
            "cwd_safe": safe_folders.allowed(agent.cwd, cfg),
            "personalities": list(PERSONALITIES),
            "tool_groups": TOOL_GROUPS,
            "soul_limit": SOUL_LIMIT,
            "background": self.background.active,
            "cwd": str(agent.cwd),
            "cwd_display": display_path(agent.cwd),
            "home": str(Path.home()),
            "usage": dict(agent.usage),
            "context": {"tokens": agent.context_tokens, "limit": limit},
            "price": next((m["price"] for m in CLAUDE_MODELS if m["name"] == cfg.model), None)
            if not cfg.open_model else None,
            "session": {"id": agent.session.id, "title": agent.session.title, "source": agent.session.source},
            "items": display_items(agent.session.messages, agent.session.tool_times,
                                   agent.session.thinking, agent.checkpoints.states(),
                                   agent.session.authors, agent.session.ratings),
            "ui": self.ui_state(),
            "running": self.running,
            "approvals": self.ui.pending_list(),
            "questions": self.ui.question_list(),
            "sessions": self.sessions(),
            "memory": {
                t: {"entries": agent.memory.entries(t), "usage": agent.memory.usage(t)} for t in ("user", "memory")
            },
            "skills": [{"name": s.name, "description": s.description} for s in agent.skills.list()],
        }


def _check_safe_folders(value, current: list) -> list[str]:
    """Full paths of folders, each once. A new one must exist; one already on the list stays even
    if it's gone for now (an unplugged drive)."""
    if not isinstance(value, list) or len(value) > 50:
        raise ValueError("safe_folders must be a list of up to 50 folders")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        raw = item.strip().strip('"').strip() if isinstance(item, str) else ""
        if not raw:
            raise ValueError("Each safe folder needs a folder path")
        if raw in current:
            path = raw
        else:
            p = Path(os.path.expanduser(raw))
            if not p.is_absolute():
                raise ValueError(f"Type the folder's full path, like {Path.home() / 'Documents'}")
            if not p.is_dir():
                raise ValueError(f"There's no folder at {p}")
            path = os.path.abspath(p)
        try:
            key = os.path.normcase(str(Path(path).resolve()))
        except (OSError, RuntimeError):
            key = os.path.normcase(path)
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def _check_quick_commands(value) -> dict:
    if not isinstance(value, dict) or len(value) > 30:
        raise ValueError("quick_commands must be up to 30 name → instructions pairs")
    out = {}
    for name, prompt in value.items():
        name = str(name).strip().lstrip("/").lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,23}", name):
            raise ValueError(f"/{name} can't be a command name: use letters, numbers, - and _ (up to 24)")
        if name in RESERVED_COMMANDS:
            raise ValueError(f"/{name} is already a built-in command")
        prompt = str(prompt or "").strip()
        if not prompt or len(prompt) > 2000:
            raise ValueError(f"/{name} needs instructions (up to 2000 characters)")
        out[name] = prompt
    return out


def _check_images(value) -> list[dict]:
    """Pictures sent with a message: [{"media_type", "data" (base64)}], checked."""
    import base64
    import binascii

    if value in (None, []):
        return []
    if not isinstance(value, list) or len(value) > MAX_IMAGES:
        raise ValueError(f"send up to {MAX_IMAGES} pictures at a time")
    out = []
    for im in value:
        if not isinstance(im, dict) or im.get("media_type") not in IMAGE_TYPES or not isinstance(im.get("data"), str):
            raise ValueError("pictures must be PNG, JPEG, GIF or WebP")
        try:
            size = len(base64.b64decode(im["data"], validate=True))
        except (binascii.Error, ValueError):
            raise ValueError("a picture couldn't be read") from None
        if size > MAX_IMAGE_BYTES:
            raise ValueError("pictures can be up to 5 MB each")
        out.append({"media_type": im["media_type"], "data": im["data"]})
    return out


def _find_in_messages(messages: list, q: str) -> str | None:
    """The first line of a chat that contains q (what you typed, its replies, the commands it ran)."""
    for m in messages:
        content = m.get("content")
        texts = [content] if isinstance(content, str) else []
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                texts.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                texts.append(summarize_args(b.get("name", ""), b.get("input") or {}, limit=300))
        for text in texts:
            low = text.lower()
            at = low.find(q)
            if at < 0:
                continue
            start = max(0, at - 60)
            snippet = text[start: at + len(q) + 100]
            snippet = re.sub(r"[`*_#>|]+|\[([^\]]*)\]\([^)]*\)|-{3,}", lambda m: m.group(1) or " ", snippet)
            return ("…" if start else "") + " ".join(snippet.split())
    return None


def _launch(path: Path, select: bool = False) -> None:
    """Open a file with the computer's default app, or show it in its folder."""
    import subprocess

    if sys.platform == "win32":
        if select:
            subprocess.Popen(["explorer", f"/select,{path}"])
        else:
            os.startfile(str(path if not select else path.parent))  # noqa: S606 - checked by the caller
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if select else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if select else path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def display_path(path: Path | str) -> str:
    """A folder as people read it: the home folder shortened to ~."""
    p, home = str(path), str(Path.home())
    if p == home:
        return "~"
    if p.startswith(home.rstrip(os.sep) + os.sep):
        return "~" + os.sep + p[len(home.rstrip(os.sep)) + 1 :]
    return p


def list_dirs(path: str | None, default: Path, show_hidden: bool = False) -> dict:
    """The sub-folders of a folder, for the folder picker. Only names, never file contents."""
    folder = Path(os.path.expanduser(path)) if path else default
    folder = folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Not a folder: {folder}")
    dirs = []
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not show_hidden and entry.name.startswith("."):
                    continue
                try:
                    if entry.is_dir():
                        dirs.append(entry.name)
                except OSError:
                    continue
    except PermissionError as e:
        raise PermissionError(f"{BRAND_SAFE_NAME} isn't allowed to open {folder}") from e
    dirs.sort(key=str.lower)
    truncated = len(dirs) > MAX_DIR_ENTRIES
    roots = (
        [f"{d}:\\" for d in string.ascii_uppercase if os.path.isdir(f"{d}:\\")]
        if sys.platform == "win32" else ["/"]
    )
    parent = folder.parent if folder.parent != folder else None
    return {
        "path": str(folder),
        "display": display_path(folder),
        "parent": str(parent) if parent else None,
        "home": str(Path.home()),
        "roots": roots,
        "dirs": [{"name": n, "path": str(folder / n)} for n in dirs[:MAX_DIR_ENTRIES]],
        "truncated": truncated,
    }


BRAND_SAFE_NAME = "Skein"


def make_handler(app: App, token: str, port: int, for_phones: bool = False):
    """The request handler. for_phones: the Wi-Fi listener, where only paired phones get in."""
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    brand_dir = app.config.home / "brand"

    class Handler(BaseHTTPRequestHandler):
        server_version = "skein"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # quiet
            pass

        # -- helpers ------------------------------------------------------------

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if "Cache-Control" not in (extra or {}):
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status: int = 200) -> None:
            self._send(status, json.dumps(data).encode("utf-8"), "application/json")

        def _error(self, status: int, message: str) -> None:
            self._json({"error": message}, status)

        def _host_ok(self) -> bool:
            if for_phones:
                return phone.host_ok(self.headers.get("Host", ""))
            return self.headers.get("Host", "") in allowed_hosts

        def _token_ok(self, query: dict) -> bool:
            given = self.headers.get("X-Skein-Token") or (query.get("t") or [""])[0]
            if for_phones:  # a paired phone's own key; the computer's key never works here
                return app.phones.check(given) is not None
            return secrets.compare_digest(given, token)

        def _body(self, limit: int = 1_000_000) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > limit:
                # Read (and drop) what's being sent before answering, so the page gets the
                # "too large" reply instead of a dropped connection. Past 64 MB, just hang up.
                left = length if length <= 64 * 1024 * 1024 else 0
                while left > 0:
                    got = self.rfile.read(min(left, 1 << 16))
                    if not got:
                        break
                    left -= len(got)
                self.close_connection = True
                raise ValueError("request too large")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        # -- routing ------------------------------------------------------------

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._error(403, "bad host")
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path.startswith("/api/"):
                if not self._token_ok(query):
                    return self._error(401, "missing or wrong token")
                if url.path == "/api/phone":
                    if for_phones:
                        return self._error(403, "Phones are managed from the computer")
                    return self._json(app.phone_state())
                if url.path == "/api/state":
                    return self._json(app.state())
                if url.path == "/api/ping":
                    return self._json({"ok": True, "version": __version__})
                if url.path == "/api/events":
                    return self._events()
                if url.path == "/api/models":
                    return self._json(app.models())
                if url.path == "/api/fs/list":
                    try:
                        return self._json(list_dirs(
                            (query.get("path") or [""])[0] or None,
                            app.agent.cwd,
                            show_hidden=(query.get("hidden") or [""])[0] == "1",
                        ))
                    except FileNotFoundError as e:
                        return self._error(404, str(e))
                    except PermissionError as e:
                        return self._error(403, str(e))
                    except OSError as e:
                        return self._error(400, f"Can't open that folder: {e}")
                if url.path == "/api/session/export":
                    try:
                        return self._json(app.export((query.get("id") or [""])[0] or None))
                    except ValueError as e:
                        return self._error(404, str(e))
                if url.path == "/api/search":
                    return self._json({"results": app.search((query.get("q") or [""])[0])})
                if url.path == "/api/file":
                    try:
                        return self._json(app.preview((query.get("path") or [""])[0]))
                    except FileNotFoundError as e:
                        return self._error(404, str(e))
                    except PermissionError:
                        return self._error(403, "Skein isn't allowed to open that file")
                    except (ValueError, OSError) as e:
                        return self._error(400, str(e))
                if url.path == "/api/image":
                    return self._image(query)
                if url.path == "/api/team":
                    return self._json({"helpers": team.status(app.config), "can_open_windows": team.IS_WINDOWS})
                if url.path == "/api/gateway":
                    return self._json(app.gateway_state())
                if url.path == "/api/schedules":
                    return self._json(app.schedules_state())
                if url.path == "/api/account":
                    return self._json(app.account_state())
                if url.path == "/api/billing":
                    return self._json(app.billing_state())
                if url.path == "/api/doctor":
                    return self._json({"checks": doctor.as_dicts(doctor.run(app.config))})
                if url.path == "/api/model":
                    return self._json(app.model_state())
                if url.path == "/api/update":
                    return self._json(update_state(app))
                if url.path == "/api/skill":
                    name = (query.get("name") or [""])[0]
                    try:
                        skill = app.agent.skills.get(name)
                    except ValueError:
                        skill = None
                    if skill is None:
                        return self._error(404, "no such skill")
                    return self._json({"name": skill.name, "description": skill.description, "body": skill.body})
                return self._error(404, "not found")
            return self._static(url.path)

        def do_POST(self) -> None:
            if not self._host_ok():
                return self._error(403, "bad host")
            url = urlsplit(self.path)
            if for_phones and url.path == "/api/pair":
                return self._pair()
            if not self._token_ok({}):  # POSTs must use the header, never the query
                return self._error(401, "missing or wrong token")
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._error(415, "expected application/json")
            if url.path.startswith("/api/phone/"):
                if for_phones:
                    return self._error(403, "Phones are managed from the computer")
                try:
                    return self._json(app.phone_action(url.path.rsplit("/", 1)[1], self._body()))
                except ValueError as e:
                    return self._error(400, str(e))
            if url.path == "/api/account" and for_phones:
                return self._error(403, "Your Skein key is managed from the computer")
            try:
                body = self._body(MAX_CHAT_BODY if url.path in ("/api/chat", "/api/extract") else 1_000_000)
            except ValueError as e:
                return self._error(413 if "too large" in str(e) else 400, str(e))
            if for_phones and url.path == "/api/settings" and "safe_folders" in body:
                return self._error(403, "Safe folders can only be changed on the computer")
            try:
                return self._post(url.path, body)
            except Busy:
                return self._error(409, "Skein is busy with a reply. Stop it or wait for it to finish.")
            except Changed as e:
                return self._json({"error": str(e), "changed": True}, 409)
            except FileNotFoundError as e:
                return self._error(404, str(e))
            except (ValueError, RevertError) as e:
                return self._error(400, str(e))
            except OSError as e:
                return self._error(400, f"That didn't work: {e}")

        def _pair(self) -> None:
            """A phone swaps the code shown on the computer for its own key."""
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._error(415, "expected application/json")
            try:
                body = self._body(10_000)
                key = app.phones.pair(str(body.get("code") or ""), str(body.get("name") or ""))
            except PermissionError as e:
                return self._error(403, str(e))
            except ValueError as e:
                return self._error(400, str(e))
            app.bus.emit("phones_changed")
            return self._json({"ok": True, "token": key})

        def _post(self, path: str, body: dict) -> None:
            if path == "/api/update/install":
                if for_phones:
                    return self._error(403, "Updates are installed from the computer")
                return self._json(install_update(app))
            if path == "/api/quit":
                if for_phones:
                    return self._error(403, "Skein is closed from the computer")
                busy = quit_app(app, bool(body.get("force")))
                return self._json({"error": busy, "busy": True}, 409) if busy else self._json({"ok": True})
            if path.startswith("/api/gateway/"):
                return self._json(app.gateway_action(path.rsplit("/", 1)[1], body))
            if path.startswith("/api/schedule/"):
                return self._json(app.schedule_action(path.rsplit("/", 1)[1], body))
            if path.startswith("/api/model/"):
                return self._json(app.model_action(path.rsplit("/", 1)[1], body))
            if path == "/api/chat":
                text = str(body.get("text") or "").strip()
                images = _check_images(body.get("images"))
                if not text and not images:
                    return self._error(400, "empty message")
                app.start_turn(text, images)
                return self._json({"ok": True})
            if path == "/api/revert":
                done = app.revert(str(body.get("id") or ""), force=body.get("force") is True)
                return self._json({"ok": True, "path": done, "display": display_path(done)})
            if path == "/api/file/open":
                done = app.open_path(str(body.get("path") or ""), str(body.get("action") or ""))
                return self._json({"ok": True, "path": done})
            if path == "/api/ui":
                return self._json({"ok": True, "ui": app.save_ui_state(body)})
            if path == "/api/stop":
                app.stop()
                return self._json({"ok": True})
            if path == "/api/approve":
                decision = body.get("decision")
                if decision not in ("allow", "deny", "always"):
                    return self._error(400, "decision must be allow, deny or always")
                if not app.ui.resolve(str(body.get("id")), decision):
                    return self._error(404, "no such approval")
                return self._json({"ok": True})
            if path == "/api/rate":
                try:
                    value = app.rate(str(body.get("session") or ""), int(body.get("index", -1)), int(body.get("value", 0)))
                except (TypeError, ValueError) as e:
                    return self._error(400, str(e))
                return self._json({"ok": True, "value": value})
            if path == "/api/answer":
                answer = " ".join(str(body.get("answer") or "").split())[:2000]
                if not answer:
                    return self._error(400, "The answer is empty")
                if not app.ui.answer(str(body.get("id")), answer):
                    return self._error(404, "That question was already answered")
                return self._json({"ok": True})
            if path == "/api/new":
                app.new_session()
                return self._json({"ok": True})
            if path == "/api/resume":
                sid = str(body.get("id") or "")
                if sid not in Session.list_ids(app.config):
                    return self._error(404, "no such session")
                app.new_session(Session.load(app.config, sid))
                return self._json({"ok": True})
            if path == "/api/settings":
                app.update_settings(body)
                return self._json({"ok": True})
            if path == "/api/memory/add":
                target = body.get("target")
                if target not in ("user", "memory"):
                    return self._error(400, "target must be user or memory")
                return self._json({"ok": True, "message": app.agent.memory.add(target, str(body.get("text") or ""))})
            if path == "/api/memory/delete":
                target = body.get("target")
                if target not in ("user", "memory"):
                    return self._error(400, "target must be user or memory")
                return self._json(
                    {"ok": True, "message": app.agent.memory.remove_entry(target, str(body.get("text") or ""))}
                )
            if path in ("/api/team/install", "/api/team/login", "/api/team/test"):
                key = str(body.get("key") or "")
                if key not in team.HELPERS:
                    return self._error(404, "no such helper")
                try:
                    if path == "/api/team/install":
                        team.open_install(key)
                        return self._json({"ok": True})
                    if path == "/api/team/login":
                        team.open_login(key, app.config)
                        return self._json({"ok": True})
                    quick = dataclasses.replace(app.config, team_timeout=180)
                    answer = team.run(key, "Reply with just the word READY.", "look", str(Path.home()), quick)
                    return self._json({"ok": True, "answer": answer})
                except team.HelperError as e:
                    return self._json({"ok": False, "error": str(e)})
                except OSError as e:
                    return self._json({"ok": False, "error": f"Couldn't open a window: {e}"})
            if path == "/api/session/rename":
                try:
                    title = app.rename_session(str(body.get("id") or ""), str(body.get("title") or ""))
                except ValueError as e:
                    return self._error(404 if "no such session" in str(e) else 400, str(e))
                return self._json({"ok": True, "title": title})
            if path == "/api/session/delete":
                try:
                    was_active = app.delete_session(str(body.get("id") or ""))
                except ValueError as e:
                    return self._error(404, str(e))
                return self._json({"ok": True, "was_active": was_active})
            if path == "/api/cwd":
                folder = app.set_cwd(str(body.get("path") or ""))
                return self._json({"ok": True, "cwd": str(folder), "cwd_display": display_path(folder)})
            if path == "/api/account":
                return self._json(app.account_action(body))
            if path == "/api/extract":
                name = str(body.get("name") or "")
                try:
                    data = base64.b64decode(str(body.get("data") or ""), validate=True)
                except (binascii.Error, ValueError):
                    raise ValueError("The file didn't arrive in one piece") from None
                text = documents.extract(name, data)
                return self._json({"text": text, "kind": documents.KINDS[documents.extension(name)]})
            if path == "/api/retry":
                text, index = body.get("text"), body.get("index")
                if index is not None and (isinstance(index, bool) or not isinstance(index, int)):
                    raise ValueError("index must be a message number")
                app.retry(None if text is None else str(text), index)
                return self._json({"ok": True})
            if path == "/api/memory/edit":
                target = body.get("target")
                if target not in ("user", "memory"):
                    return self._error(400, "target must be user or memory")
                message = app.agent.memory.update_entry(target, str(body.get("old") or ""), str(body.get("new") or ""))
                return self._json({"ok": True, "message": message})
            if path == "/api/skill/save":
                name = str(body.get("name") or "").strip()
                original = str(body.get("original") or "").strip()
                skills = app.agent.skills
                exists = skills.get(name) is not None  # also validates the name
                if exists and name != original:
                    return self._error(409, f"A skill called {name} already exists")
                _, created = skills.save(name, str(body.get("description") or ""), str(body.get("body") or ""))
                if original and original != name and skills.get(original) is not None:
                    skills.delete(original)
                return self._json({"ok": True, "name": name, "created": created})
            if path == "/api/skill/delete":
                app.agent.skills.delete(str(body.get("name") or ""))
                return self._json({"ok": True})
            return self._error(404, "not found")

        def _image(self, query: dict) -> None:
            """A picture from a message of the open chat."""
            import base64

            try:
                msg, n = int((query.get("msg") or ["-1"])[0]), int((query.get("n") or ["-1"])[0])
                sid = (query.get("s") or [""])[0]
                session = app.agent.session
                if sid and sid != session.id:
                    session = Session.load(app.config, Session.file_for(app.config, sid).stem)
                if msg < 0 or n < 0:
                    raise IndexError
                content = session.messages[msg]["content"]
                block = [b for b in content if isinstance(b, dict) and b.get("type") == "image"][n]
                source = block["source"]
                if source.get("media_type") not in IMAGE_TYPES:
                    raise ValueError
                data = base64.b64decode(source["data"])
            except (ValueError, IndexError, KeyError, TypeError, OSError):
                return self._error(404, "no such image")
            return self._send(200, data, source["media_type"], {"Cache-Control": "private, max-age=3600"})

        def _events(self) -> None:
            q = app.bus.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.bus.unsubscribe(q)
                self.close_connection = True

        def _static(self, path: str) -> None:
            name = path.lstrip("/") or "index.html"
            if "/" in name or "\\" in name or name.startswith("."):
                return self._error(404, "not found")
            file = None
            if name in BRAND_FILES and (brand_dir / name).is_file():
                file = brand_dir / name
            elif name == "logo-steel.svg" and (brand_dir / "logo.svg").is_file():
                # The steel accent swaps in a steel logo; a custom logo stays as it is.
                file = brand_dir / "logo.svg"
            elif (STATIC / name).is_file():
                file = STATIC / name
            if file is None:
                return self._error(404, "not found")
            ctype = CONTENT_TYPES.get(file.suffix.lower(), "application/octet-stream")
            extra = {}
            if name == "index.html":
                extra["Content-Security-Policy"] = (
                    "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                )
                extra["X-Frame-Options"] = "DENY"
            body = file.read_bytes()
            if name == "index.html":
                body = _version_icon(body, brand_dir)
            return self._send(200, body, ctype, extra)

    return Handler


def _version_icon(page: bytes, brand_dir: Path) -> bytes:
    """Point the page at favicon.png?v=<its fingerprint>. Browsers keep tab icons long after
    the file changes (they ignore no-store for them); a new address makes them fetch it again."""
    icon = brand_dir / "favicon.png"
    if not icon.is_file():
        icon = STATIC / "favicon.png"
    try:
        tag = hashlib.sha256(icon.read_bytes()).hexdigest()[:10]
    except OSError:
        return page
    return page.replace(b'href="favicon.png"', f'href="favicon.png?v={tag}"'.encode(), 1)


class PhoneAccess:
    """The listener phones use (all network addresses, the port after the app's)."""

    def __init__(self, app: App, port: int, bind: str = "0.0.0.0"):
        self.app, self.port, self.bind = app, port, bind
        self.server: ThreadingHTTPServer | None = None
        self.error = ""
        self._lock = threading.Lock()

    @property
    def on(self) -> bool:
        return self.server is not None

    def start(self) -> bool:
        with self._lock:
            if self.server is not None:
                return True
            try:
                server = ThreadingHTTPServer((self.bind, self.port), make_handler(self.app, "", self.port, for_phones=True))
            except OSError:
                self.error = f"Port {self.port} is in use by another program, so phones can't connect."
                return False
            server.daemon_threads = True
            self.port = server.server_port
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
            self.server, self.error = server, ""
            return True

    def stop(self) -> None:
        with self._lock:
            server, self.server = self.server, None
        if server is not None:
            server.shutdown()
            server.server_close()


def update_state(app: App) -> dict:
    updater = getattr(app, "updater", None)
    if updater is None:  # started without main(), e.g. in tests
        return skein_updates.Updater(app.config).state()
    return updater.state()


def install_update(app: App) -> dict:
    """The "restart to install" button: the updater downloads and checks the installer, runs it
    and then closes this server. The installer opens Skein again (see updates.py)."""
    updater = getattr(app, "updater", None)
    if updater is None:
        raise ValueError("Updates aren't available here.")
    if app.running:
        raise Busy()
    if getattr(app, "_model_job", ""):
        raise ValueError("Skein is making or training your model. Install the update when that's done.")
    try:
        return updater.install()
    except skein_updates.UpdateError as e:
        raise ValueError(str(e)) from None


def quit_app(app: App, force: bool = False) -> str:
    """Skein.exe asks this when its window is closed. Returns why not ("" means closing), unless
    forced: then a reply in progress is stopped and a model job is left behind."""
    quit = getattr(app, "quit", None)
    if quit is None:
        raise ValueError("Skein can't be closed from here.")
    if not force:
        if app.running:
            return "Skein is still working on a reply."
        if getattr(app, "_model_job", ""):
            return "Skein is still making or training your model. Quitting stops it."
    threading.Timer(0.2, quit).start()  # after this reply has gone out
    return ""


def _token(config: Config) -> str:
    path = config.home / "ui-token"
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 32:
            return value
    value = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


def _already_running(port: int, token: str) -> bool:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", headers={"X-Skein-Token": token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=1.5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _fail(message: str) -> int:
    """Report a startup problem. From the desktop shortcut the console window is
    minimized, so on Windows also show the message in a dialog box."""
    print(message)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Skein", 0x10)
        except Exception:  # noqa: BLE001
            pass
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skein ui", description="Open the Skein app window.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Don't open a browser tab.")
    parser.add_argument("--ollama", action="store_true", help="Use a free local model through Ollama.")
    parser.add_argument("--claude", action="store_true", help="Use Claude through the Anthropic API.")
    args = parser.parse_args(argv)

    config = Config.load()
    if args.ollama:
        config.provider = "ollama"
    elif args.claude:
        config.provider = "anthropic"
    config.ensure_dirs()
    starter_skills.install(config)
    token = _token(config)

    url = f"http://127.0.0.1:{args.port}/#t={token}"
    if _already_running(args.port, token):
        print(f"Skein is already running. Opening {url.split('#')[0]}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    try:
        start = Path(config.ui_cwd).expanduser() if config.ui_cwd else Path.home()
        app = App(config, start if start.is_dir() else Path.home())
    except Exception as e:  # noqa: BLE001 - e.g. a broken config
        return _fail(f"Couldn't start Skein: {e}")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app, token, args.port))
    except OSError:
        return _fail(f"Port {args.port} is in use by another program. Try `skein ui --port {args.port + 1}`.")
    server.daemon_threads = True
    app.quit = server.shutdown  # Skein.exe's window closing (quit_app)
    app.updater = skein_updates.Updater(config, quit=server.shutdown)
    app.updater.start()
    app.phone = PhoneAccess(app, args.port + 1)
    if config.phone_access and app.phone.start():
        for ip in phone.addresses():
            print(f"Phones can use Skein at http://{ip}:{app.phone.port}")

    print(f"Skein {__version__} is running at http://127.0.0.1:{args.port}")
    print("Keep this window open while you use Skein. Close it (or press Ctrl+C) to stop.")
    if not app.background.start():
        print("Telegram, Discord and scheduled tasks are being run by another copy of Skein (skein gateway).")
    threading.Thread(target=app._auto_train_loop, name="skein-auto-train", daemon=True).start()
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        app._auto_stop.set()
        app.stop()
        app.background.stop()
        if app.phone:
            app.phone.stop()
        server.server_close()
        time.sleep(0.1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
