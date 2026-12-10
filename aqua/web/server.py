"""The aqua app window: a small local web server plus a browser page.

`aqua ui` starts the server on 127.0.0.1 and opens the page. The page talks to
the server over a JSON API and receives live updates (streamed text, tool
calls, approval requests) as server-sent events.

Security: the server only listens on 127.0.0.1, rejects requests whose Host
header isn't local (DNS rebinding), and every API call must carry a secret
token. Cross-site pages can't read the token or send the custom header, so
they can't drive the agent.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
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
from ..config import Config
from ..display import display_items, export_filename, export_markdown, summarize_args, tool_meta
from ..errors import friendly_error
from ..ollama import OllamaError, list_models, normalize_host
from ..session import Session

STATIC = Path(__file__).parent / "static"
CLAUDE_MODELS = [
    {"name": "claude-opus-5-5", "label": "Opus 5.5", "note": "Most capable"},
    {"name": "claude-sonnet-5-5", "label": "Sonnet 5.5", "note": "Fast and capable, costs less"},
    {"name": "claude-haiku-5-5", "label": "Haiku 5.5", "note": "Fastest, lowest cost"},
]
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_DIR_ENTRIES = 500
DEFAULT_PORT = 8642
# Files a user may override in ~/.aqua/brand/ to rebrand the app window.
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

    def __init__(self, app: "App"):
        self.app = app
        self.bus = app.bus
        self.stop = threading.Event()
        self.pending: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._tool_started = 0.0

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
        self._tool_started = time.monotonic()
        self.bus.emit("tool_call", name=name, summary=summarize_args(name, args), meta=tool_meta(name, args))

    def tool_result(self, name: str, output: str, is_error: bool) -> None:
        elapsed = round(time.monotonic() - self._tool_started, 1) if self._tool_started else None
        self.bus.emit("tool_result", name=name, output=output[:20000], is_error=is_error, elapsed=elapsed)
        self._check()

    def server_tool(self, name: str, args: dict) -> None:
        self.bus.emit("web", name=name, summary=summarize_args(name, args))

    def notice(self, message: str) -> None:
        self.bus.emit("notice", message=message)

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
        self.agent = self._make_agent()

    def _client_for(self):
        if self.config.provider == "ollama":
            return None
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def _make_agent(self, session: Session | None = None):
        from ..agent import Agent

        return Agent(self.config, self._client_for(), self.ui, cwd=self.cwd, session=session)

    # -- actions ----------------------------------------------------------------

    def start_turn(self, text: str) -> None:
        with self._lock:
            if self.running:
                raise Busy()
            self.running = True
        self.ui.stop.clear()
        threading.Thread(target=self._turn, args=(text,), daemon=True).start()

    def _turn(self, text: str) -> None:
        self.bus.emit("turn_start", text=text)
        error = None
        try:
            self.agent.run(text)
        except KeyboardInterrupt:
            self.bus.emit("notice", message="Stopped.")
        except Exception as e:  # noqa: BLE001 - every failure must reach the page
            explained = friendly_error(e, self.config.active_model)
            error = explained[0] if explained else f"Something went wrong: {type(e).__name__}: {e}"
        finally:
            with self._lock:
                self.running = False
            self.bus.emit("turn_end", error=error, usage=dict(self.agent.usage))

    def stop(self) -> None:
        self.ui.stop.set()

    def new_session(self, session: Session | None = None) -> None:
        with self._lock:
            if self.running:
                raise Busy()
            self.agent = self._make_agent(session)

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

    def retry(self, text: str | None = None) -> None:
        """Run the latest user message again, optionally edited, dropping what came after it."""
        with self._lock:
            if self.running:
                raise Busy()
            messages = self.agent.session.messages
            idx = next((i for i in range(len(messages) - 1, -1, -1)
                        if messages[i].get("role") == "user" and isinstance(messages[i].get("content"), str)), None)
            if idx is None:
                raise ValueError("There's no message to retry yet")
            original = messages[idx]["content"]
            new_text = original if text is None else str(text).strip()
            if not new_text:
                raise ValueError("The message is empty")
            del messages[idx:]
            if idx == 0:
                self.agent.session.title = ""
            self.agent.session.save()
        self.start_turn(new_text)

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
        self._session_cache.pop(session_id, None)
        if active:
            self.new_session()
        return active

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
        restart = False
        if updates.get("provider") in ("anthropic", "ollama") and updates["provider"] != self.config.provider:
            allowed["provider"] = updates["provider"]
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
        backend = getattr(self.agent, "backend", None)
        if "ollama_host" in allowed and backend is not None and hasattr(backend, "host"):
            backend.host = allowed["ollama_host"]
        if restart:
            self.new_session()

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
                    cached = (mtime, data.get("title") or "Untitled", " ".join(str(first).split())[:160])
                    self._session_cache[sid] = cached
                out.append({"id": sid, "title": cached[1], "snippet": cached[2], "updated": mtime})
            except (OSError, ValueError):
                continue
        return out

    def state(self) -> dict:
        agent = self.agent
        cfg = self.config
        return {
            "version": __version__,
            "config": {
                "provider": cfg.provider,
                "model": cfg.active_model,
                "claude_model": cfg.model,
                "ollama_model": cfg.ollama_model,
                "approvals": cfg.approvals,
                "show_thinking": cfg.show_thinking,
                "effort": cfg.effort,
                "web_tools": cfg.web_tools,
                "ollama_host": cfg.ollama_host,
                "ollama_num_ctx": cfg.ollama_num_ctx,
            },
            "cwd": str(agent.cwd),
            "cwd_display": display_path(agent.cwd),
            "home": str(Path.home()),
            "usage": dict(agent.usage),
            "session": {"id": agent.session.id, "title": agent.session.title},
            "items": display_items(agent.session.messages, agent.session.tool_times),
            "running": self.running,
            "approvals": self.ui.pending_list(),
            "sessions": self.sessions(),
            "memory": {
                t: {"entries": agent.memory.entries(t), "usage": agent.memory.usage(t)} for t in ("user", "memory")
            },
            "skills": [{"name": s.name, "description": s.description} for s in agent.skills.list()],
        }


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


BRAND_SAFE_NAME = "aqua"


def make_handler(app: App, token: str, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    brand_dir = app.config.home / "brand"

    class Handler(BaseHTTPRequestHandler):
        server_version = "aqua"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # quiet
            pass

        # -- helpers ------------------------------------------------------------

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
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
            return self.headers.get("Host", "") in allowed_hosts

        def _token_ok(self, query: dict) -> bool:
            given = self.headers.get("X-Aqua-Token") or (query.get("t") or [""])[0]
            return secrets.compare_digest(given, token)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1_000_000:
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
                if url.path == "/api/team":
                    return self._json({"helpers": team.status(app.config), "can_open_windows": team.IS_WINDOWS})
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
            if not self._token_ok({}):  # POSTs must use the header, never the query
                return self._error(401, "missing or wrong token")
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._error(415, "expected application/json")
            try:
                body = self._body()
            except ValueError as e:
                return self._error(400, str(e))
            try:
                return self._post(url.path, body)
            except Busy:
                return self._error(409, "aqua is busy with a reply. Stop it or wait for it to finish.")
            except ValueError as e:
                return self._error(400, str(e))

        def _post(self, path: str, body: dict) -> None:
            if path == "/api/chat":
                text = str(body.get("text") or "").strip()
                if not text:
                    return self._error(400, "empty message")
                app.start_turn(text)
                return self._json({"ok": True})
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
            if path == "/api/retry":
                text = body.get("text")
                app.retry(None if text is None else str(text))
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
            return self._send(200, file.read_bytes(), ctype, extra)

    return Handler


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
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", headers={"X-Aqua-Token": token})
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

            ctypes.windll.user32.MessageBoxW(None, message, "aqua", 0x10)
        except Exception:  # noqa: BLE001
            pass
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aqua ui", description="Open the aqua app window.")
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
    token = _token(config)

    url = f"http://127.0.0.1:{args.port}/#t={token}"
    if _already_running(args.port, token):
        print(f"aqua is already running. Opening {url.split('#')[0]}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    try:
        start = Path(config.ui_cwd).expanduser() if config.ui_cwd else Path.home()
        app = App(config, start if start.is_dir() else Path.home())
    except Exception as e:  # noqa: BLE001 - e.g. a broken config
        return _fail(f"Couldn't start aqua: {e}")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app, token, args.port))
    except OSError:
        return _fail(f"Port {args.port} is in use by another program. Try `aqua ui --port {args.port + 1}`.")
    server.daemon_threads = True

    print(f"aqua {__version__} is running at http://127.0.0.1:{args.port}")
    print("Keep this window open while you use aqua. Close it (or press Ctrl+C) to stop.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
        server.server_close()
        time.sleep(0.1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
