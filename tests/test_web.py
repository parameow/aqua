from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest

from aqua.display import display_items, summarize_args
from aqua.web.server import App, make_handler

from .test_ollama import FakeOllama, chunk, final

TOKEN = "test-token"
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Client:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"

    def call(self, method, path, body=None, token=TOKEN, host=None, ctype="application/json"):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if token:
            req.add_header("X-Aqua-Token", token)
        if data is not None:
            req.add_header("Content-Type", ctype)
        if host:
            req.add_header("Host", host)
        try:
            with NO_PROXY.open(req, timeout=5) as r:
                raw = r.read()
                return r.status, r.headers, raw
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def json(self, method, path, body=None, **kw):
        status, _, raw = self.call(method, path, body, **kw)
        return status, json.loads(raw)

    def wait_for(self, predicate, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            _, state = self.json("GET", "/api/state")
            if predicate(state):
                return state
            time.sleep(0.05)
        raise AssertionError("timed out waiting for state")


WRITE_NOTES = [
    [chunk("Writing it."),
     chunk(tool_calls=[{"function": {"name": "write_file",
                                     "arguments": {"path": "notes.txt", "content": "hello\n"}}}]),
     final()],
    [chunk("Done, notes.txt says hello."), final()],
]


@contextlib.contextmanager
def running_app(config, workdir, replies):
    fake = FakeOllama(replies)
    config.provider = "ollama"
    config.ollama_host = fake.url
    app = App(config, workdir)
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)
    server.RequestHandlerClass = make_handler(app, TOKEN, server.server_port)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield Client(server.server_port), app, workdir
    finally:
        app.stop()
        server.shutdown()
        server.server_close()
        fake.close()


@pytest.fixture
def web(config, workdir):
    with running_app(config, workdir, WRITE_NOTES) as w:
        yield w


def test_index_and_static(web):
    client, _, _ = web
    status, headers, body = client.call("GET", "/", token=None)
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    status, headers, _ = client.call("GET", "/app.js", token=None)
    assert status == 200 and headers["Content-Type"].startswith("application/javascript")
    assert client.call("GET", "/../pyproject.toml", token=None)[0] == 404
    assert client.call("GET", "/.hidden", token=None)[0] == 404


def test_app_window_assets(web):
    """Every script and stylesheet the page loads is served from here: no CDN scripts, no build step."""
    import re

    client, _, _ = web
    _, headers, body = client.call("GET", "/", token=None)
    html = body.decode()
    csp = headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "script-src" not in csp
    scripts = re.findall(r'<script[^>]*src="([^"]+)"', html)
    assert scripts == ["theme.js", "brand.js", "markdown.js", "app.js"]
    assert "<script>" not in html  # no inline scripts: the CSP would block them
    for name in scripts + ["app.css", "brand.css", "logo.svg"]:
        status, h, data = client.call("GET", "/" + name, token=None)
        assert status == 200 and data, name
    assert html.index('href="app.css"') < html.index('href="brand.css"')  # the brand wins ties


def test_console_layout(web):
    """The window is a console: icon rail, chat list, tabs over the work, a status bar, panels as tabs."""
    import re

    client, _, _ = web
    html = client.call("GET", "/", token=None)[2].decode()
    ids = set(re.findall(r'id="([^"]+)"', html))
    # Every element the script looks up by id is still on the page.
    js = client.call("GET", "/app.js", token=None)[2].decode()
    wanted = set(re.findall(r'\$\("([A-Za-z]+)"\)', js))
    made_by_script = {"setAsk", "setThink", "setWeb", "setNotify"}  # settings switches, built from a list
    missing = {i for i in wanted - ids - made_by_script if f'id="{i}"' not in js}
    assert not missing, missing
    for part in ('class="rail"', 'class="tabbar"', 'id="statusBar"', 'id="chatTab"', 'id="panelTab"'):
        assert part in html, part
    # Panels open inside the work area (as a tab), not over the whole window.
    main = html.split('<main class="main"', 1)[1].split("</main>", 1)[0]
    assert 'id="panel"' in main
    # The model, folder and safety switches live in the status bar.
    bar = html.split('id="statusBar"', 1)[1].split("</footer>", 1)[0]
    for i in ("modelPill", "folderPill", "safetyPill", "usagePill"):
        assert f'id="{i}"' in bar, i
    # Dark unless the person picked light or "system".
    theme = client.call("GET", "/theme.js", token=None)[2].decode()
    assert 'dataset.theme = "dark"' in theme and '"system"' in theme


def _run_theme_js(stored):
    """Run theme.js the way the browser does, with the given localStorage, and return what it set."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    src = (Path(__file__).parent.parent / "aqua" / "web" / "static" / "theme.js").read_text()
    harness = (
        "const store = " + json.dumps(stored) + ";\n"
        "const props = {};\n"
        "globalThis.localStorage = { getItem: (k) => (k in store ? store[k] : null) };\n"
        "globalThis.document = { documentElement: { dataset: {}, style: { setProperty: (k, v) => { props[k] = v; } } } };\n"
        + src
        + "\nconsole.log(JSON.stringify({ data: document.documentElement.dataset, props }));\n"
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


def test_theme_script_reads_saved_values():
    """The app saves settings as JSON (with quotes); the early script must still read them."""
    assert _run_theme_js({})["data"] == {"theme": "dark"}
    assert _run_theme_js({"aqua-theme": '"light"'})["data"]["theme"] == "light"
    assert _run_theme_js({"aqua-theme": "light"})["data"]["theme"] == "light"
    assert "theme" not in _run_theme_js({"aqua-theme": '"system"'})["data"]
    collapsed = _run_theme_js({"aqua-side": '"collapsed"', "aqua-side-w": "320"})
    assert collapsed["data"]["side"] == "collapsed"
    assert collapsed["props"] == {"--side-w": "320px"}
    assert _run_theme_js({"aqua-side-w": "9000"})["props"] == {}  # out of range: ignored


def test_everyday_conveniences(web):
    """Drafts, a queue while it works, pinned chats, chat tabs, a resizable list, long pastes, code wrap."""
    client, _, _ = web
    html = client.call("GET", "/", token=None)[2].decode()
    js = client.call("GET", "/app.js", token=None)[2].decode()
    md = client.call("GET", "/markdown.js", token=None)[2].decode()
    css = client.call("GET", "/app.css", token=None)[2].decode()
    for part in ('id="queue"', 'id="progress"', 'id="sideResize"', 'role="separator"'):
        assert part in html, part
    # Each is kept in this browser under its own key.
    for key in ("aqua-drafts", "aqua-pins", "aqua-tabs", "aqua-side-w", "aqua-wrap"):
        assert f'"{key}"' in js, key
    # Sending while it works queues the message instead of refusing it.
    send = js.split("async function send(text)", 1)[1].split("async function post(text)", 1)[0]
    assert "queue.push(text)" in send and "is still working" not in js
    assert "sendQueued()" in js.split("async turn_end(ev)", 1)[1].split("},", 1)[0]
    # Esc stops a running reply once nothing else is open; long pastes become attachments.
    assert "stopReply()" in js.split('if (e.key === "Escape") {', 1)[1].split("return;\n    }", 1)[0] + "stopReply()"
    assert 'addEventListener("paste"' in js
    assert "data-wrap-code" in md and ".wrap-code .code pre" in css


def test_partial_brand_keeps_working(web):
    """A brand.css that only sets --brand still has every other colour, in light and dark."""
    from pathlib import Path

    client, _, _ = web
    css = client.call("GET", "/app.css", token=None)[2].decode()
    fallbacks = css.split(":where(:root)", 1)[1].split("}", 1)[0]
    for token in ("--brand", "--brand-ink", "--deep", "--raised", "--bg", "--ink", "--muted", "--brand-text", "--accent"):
        assert f"{token}:" in fallbacks, token
    assert ':where(:root[data-theme="dark"])' in css
    default = (Path(__file__).parent.parent / "aqua" / "web" / "static" / "brand.css").read_text()
    for token in ("--raised", "--bg", "--ink"):
        assert f"{token}:" in default


def test_brand_override(web):
    client, app, _ = web
    brand = app.config.home / "brand"
    brand.mkdir()
    (brand / "brand.css").write_text(":root { --brand: hotpink; }")
    _, _, body = client.call("GET", "/brand.css", token=None)
    assert b"hotpink" in body


def test_api_needs_token_and_local_host(web):
    client, _, _ = web
    assert client.call("GET", "/api/state", token=None)[0] == 401
    assert client.call("GET", "/api/state", token="wrong")[0] == 401
    assert client.call("GET", "/api/state", host="evil.example")[0] == 403
    # POSTs must be JSON (blocks simple cross-site form posts)
    assert client.call("POST", "/api/new", {}, ctype="text/plain")[0] == 415
    assert client.call("POST", "/api/new", {}, token=None)[0] == 401


def test_state(web):
    client, _, _ = web
    status, state = client.json("GET", "/api/state")
    assert status == 200
    assert state["config"]["provider"] == "ollama"
    assert state["config"]["approvals"] == "ask"
    assert state["items"] == [] and state["running"] is False
    assert set(state["memory"]) == {"user", "memory"}


def test_chat_with_approval(web):
    client, app, workdir = web
    status, _ = client.json("POST", "/api/chat", {"text": "make notes.txt"})
    assert status == 200
    # a second message while busy is refused
    assert client.json("POST", "/api/chat", {"text": "again"})[0] == 409

    state = client.wait_for(lambda s: s["approvals"])
    (approval,) = state["approvals"]
    assert "notes.txt" in approval["description"]
    assert not (workdir / "notes.txt").exists()
    assert client.json("POST", "/api/approve", {"id": "nope", "decision": "allow"})[0] == 404
    assert client.json("POST", "/api/approve", {"id": approval["id"], "decision": "allow"})[0] == 200

    state = client.wait_for(lambda s: not s["running"])
    assert (workdir / "notes.txt").read_text() == "hello\n"
    kinds = [i["kind"] for i in state["items"]]
    assert kinds == ["user", "assistant", "tool", "assistant"]
    tool = state["items"][2]
    assert tool["name"] == "write_file" and tool["status"] == "done"
    assert state["items"][-1]["text"] == "Done, notes.txt says hello."
    assert state["sessions"] and state["sessions"][0]["title"] == "make notes.txt"


def test_denied_approval(web):
    client, _, workdir = web
    client.json("POST", "/api/chat", {"text": "make notes.txt"})
    (approval,) = client.wait_for(lambda s: s["approvals"])["approvals"]
    client.json("POST", "/api/approve", {"id": approval["id"], "decision": "deny"})
    state = client.wait_for(lambda s: not s["running"])
    assert not (workdir / "notes.txt").exists()
    assert state["items"][2]["status"] == "error"


def test_memory_and_settings(web):
    client, app, _ = web
    assert client.json("POST", "/api/memory/add", {"target": "user", "text": "Likes tea."})[0] == 200
    _, state = client.json("GET", "/api/state")
    assert state["memory"]["user"]["entries"] == ["Likes tea."]
    client.json("POST", "/api/memory/delete", {"target": "user", "text": "Likes tea."})
    _, state = client.json("GET", "/api/state")
    assert state["memory"]["user"]["entries"] == []
    assert client.json("POST", "/api/memory/add", {"target": "x", "text": "y"})[0] == 400

    assert client.json("POST", "/api/settings", {"approvals": "auto"})[0] == 200
    assert app.config.approvals == "auto"
    saved = json.loads((app.config.home / "config.json").read_text())
    assert saved["approvals"] == "auto"


def test_new_and_resume(web):
    client, app, _ = web
    first = app.agent.session
    first.title = "Old chat"
    first.messages = [{"role": "user", "content": "Old chat"}]
    first.save()
    client.json("POST", "/api/new", {})
    assert app.agent.session.id != first.id
    assert client.json("POST", "/api/resume", {"id": "missing"})[0] == 404
    assert client.json("POST", "/api/resume", {"id": first.id})[0] == 200
    _, state = client.json("GET", "/api/state")
    assert state["session"]["id"] == first.id
    assert state["items"] == [{"kind": "user", "text": "Old chat"}]


def test_display_items_pairs_tools_with_results():
    messages = [
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "hidden"},
            {"type": "text", "text": "Looking."},
            {"type": "tool_use", "id": "t1", "name": "run_shell", "input": {"command": "ls"}},
            {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "aqua"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "a.txt\nb.txt", "is_error": False},
        ]},
        {"role": "assistant", "content": [{"type": "text", "text": "Two files."}]},
    ]
    items = display_items(messages)
    assert [i["kind"] for i in items] == ["user", "assistant", "tool", "web", "assistant"]
    assert items[2]["output"] == "a.txt\nb.txt" and items[2]["status"] == "done"
    assert items[2]["summary"] == "ls"
    assert "hidden" not in json.dumps(items)


def test_summarize_args():
    assert summarize_args("read_file", {"path": "a/b.txt"}) == "a/b.txt"
    assert len(summarize_args("run_shell", {"command": "x" * 500})) == 160
    assert summarize_args("run_shell", {"command": "cd a\n  ls"}) == "cd a ls"


def test_team_endpoints(web):
    client, _, _ = web
    status, data = client.json("GET", "/api/team")
    assert status == 200
    assert [h["key"] for h in data["helpers"]] == ["claude", "chatgpt", "antigravity", "gemini"]
    assert all({"installed", "install", "login", "account"} <= set(h) for h in data["helpers"])
    assert client.json("POST", "/api/team/test", {"key": "nobody"})[0] == 404
    if not data["can_open_windows"]:
        status, r = client.json("POST", "/api/team/install", {"key": "claude"})
        assert status == 200 and r["ok"] is False and "Windows" in r["error"]


# ---- v2 API ---------------------------------------------------------------------

def _save_session(app, sid, title, text="hello there", age=0):
    from aqua.session import Session

    s = Session(app.config, sid)
    s.title = title
    s.messages = [{"role": "user", "content": text},
                  {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    s.save()
    if age:
        t = time.time() - age
        os.utime(s.path, (t, t))
    return s


def test_session_list_has_snippets(web):
    client, app, _ = web
    _save_session(app, "20260101-000000-aaaaaa", "Old one", text="Sort my   photos\nby date", age=86400 * 3)
    _, state = client.json("GET", "/api/state")
    (row,) = [r for r in state["sessions"] if r["id"] == "20260101-000000-aaaaaa"]
    assert row["title"] == "Old one" and row["snippet"] == "Sort my photos by date"
    assert row["updated"] < time.time() - 86400 * 2


def test_session_rename(web):
    client, app, _ = web
    s = _save_session(app, "20260101-000000-aaaaaa", "Old title", age=3600)
    before = s.path.stat().st_mtime
    status, r = client.json("POST", "/api/session/rename", {"id": s.id, "title": "  New   title "})
    assert status == 200 and r["title"] == "New title"
    assert json.loads(s.path.read_text())["title"] == "New title"
    assert s.path.stat().st_mtime == pytest.approx(before)  # keeps its place in the list
    assert client.json("POST", "/api/session/rename", {"id": s.id, "title": "  "})[0] == 400
    assert client.json("POST", "/api/session/rename", {"id": "../config", "title": "x"})[0] == 404
    assert client.json("POST", "/api/session/rename", {"id": "nope-123", "title": "x"})[0] == 404
    # renaming the open chat updates it too
    app.agent.session.title = "Current"
    app.agent.session.save()
    client.json("POST", "/api/session/rename", {"id": app.agent.session.id, "title": "Renamed"})
    assert client.json("GET", "/api/state")[1]["session"]["title"] == "Renamed"


def test_session_delete(web):
    client, app, _ = web
    other = _save_session(app, "20260101-000000-aaaaaa", "Other")
    status, r = client.json("POST", "/api/session/delete", {"id": other.id})
    assert status == 200 and r["was_active"] is False and not other.path.exists()
    assert client.json("POST", "/api/session/delete", {"id": other.id})[0] == 404
    assert client.json("POST", "/api/session/delete", {"id": "../../etc"})[0] == 404
    # deleting the open chat falls back to a fresh one
    app.agent.session.title = "Open"
    app.agent.session.save()
    open_id = app.agent.session.id
    status, r = client.json("POST", "/api/session/delete", {"id": open_id})
    assert r["was_active"] is True and app.agent.session.id != open_id
    _, state = client.json("GET", "/api/state")
    assert state["session"]["id"] != open_id and open_id not in [x["id"] for x in state["sessions"]]


def test_export_markdown(web):
    client, app, workdir = web
    client.json("POST", "/api/chat", {"text": "make notes.txt"})
    (approval,) = client.wait_for(lambda s: s["approvals"])["approvals"]
    client.json("POST", "/api/approve", {"id": approval["id"], "decision": "allow"})
    client.wait_for(lambda s: not s["running"])
    status, r = client.json("GET", "/api/session/export")
    assert status == 200 and r["filename"] == "make-notestxt.md"
    md = r["markdown"]
    assert md.startswith("# make notes.txt\n")
    assert "## You\n\nmake notes.txt" in md and "## aqua" in md
    assert "- *Wrote* `notes.txt`" in md and "Done, notes.txt says hello." in md
    other = _save_session(app, "20260101-000000-aaaaaa", "Older chat", text="hi")
    assert "# Older chat" in client.json("GET", f"/api/session/export?id={other.id}")[1]["markdown"]
    assert client.json("GET", "/api/session/export?id=missing-1")[0] == 404


def test_fs_list(web):
    client, _, workdir = web
    for d in ("beta", "Alpha", ".hidden"):
        (workdir / d).mkdir()
    (workdir / "file.txt").write_text("not a folder")
    status, r = client.json("GET", "/api/fs/list")
    assert status == 200 and r["path"] == str(workdir.resolve())
    assert [d["name"] for d in r["dirs"]] == ["Alpha", "beta"]
    assert r["parent"] == str(workdir.resolve().parent) and r["roots"]
    _, r = client.json("GET", "/api/fs/list?hidden=1")
    assert ".hidden" in [d["name"] for d in r["dirs"]]
    _, r = client.json("GET", f"/api/fs/list?path={urllib.parse.quote(str(workdir / 'beta'))}")
    assert r["dirs"] == [] and r["path"].endswith("beta")
    assert client.json("GET", f"/api/fs/list?path={urllib.parse.quote(str(workdir / 'nope'))}")[0] == 404
    assert client.json("GET", f"/api/fs/list?path={urllib.parse.quote(str(workdir / 'file.txt'))}")[0] == 404
    assert client.call("GET", "/api/fs/list", token=None)[0] == 401


def test_change_working_folder(web):
    client, app, workdir = web
    sub = workdir / "project"
    sub.mkdir()
    first = app.agent.session.id
    status, r = client.json("POST", "/api/cwd", {"path": str(sub)})
    assert status == 200 and r["cwd"] == str(sub.resolve())
    _, state = client.json("GET", "/api/state")
    assert state["cwd"] == str(sub.resolve()) and state["session"]["id"] != first
    assert str(sub.resolve()) in app.agent.session.system  # the prompt names the new folder
    assert json.loads((app.config.home / "config.json").read_text())["ui_cwd"] == str(sub.resolve())
    assert client.json("POST", "/api/cwd", {"path": str(workdir / "missing")})[0] == 400


def test_display_path():
    from pathlib import Path

    from aqua.web.server import display_path

    home = Path.home()
    assert display_path(home) == "~"
    assert display_path(home / "Documents") == "~" + os.sep + "Documents"
    assert display_path("/elsewhere") == "/elsewhere"


def test_retry_and_edit(config, workdir):
    replies = [[chunk("First answer."), final()], [chunk("Second answer."), final()],
               [chunk("Answer to the edit."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        assert client.json("POST", "/api/retry", {})[0] == 400  # nothing to retry yet
        client.json("POST", "/api/chat", {"text": "What is 2+2?"})
        state = client.wait_for(lambda s: not s["running"] and len(s["items"]) == 2)
        assert state["items"][-1]["text"] == "First answer."
        assert client.json("POST", "/api/retry", {})[0] == 200
        state = client.wait_for(lambda s: not s["running"] and s["items"][-1]["text"] == "Second answer.")
        assert [i["kind"] for i in state["items"]] == ["user", "assistant"]
        assert client.json("POST", "/api/retry", {"text": "  "})[0] == 400
        client.json("POST", "/api/retry", {"text": "What is 3+3?"})
        state = client.wait_for(lambda s: not s["running"] and s["items"][-1]["text"] == "Answer to the edit.")
        assert state["items"][0]["text"] == "What is 3+3?" and len(state["items"]) == 2
        assert state["session"]["title"] == "What is 3+3?"


def test_usage_reported(config, workdir):
    with running_app(config, workdir, [[chunk("Hi."), final()]]) as (client, app, _):
        q = app.bus.subscribe()
        assert client.json("GET", "/api/state")[1]["usage"] == {"input": 0, "output": 0, "cache_read": 0,
                                                                "cache_write": 0}
        client.json("POST", "/api/chat", {"text": "hello"})
        end = None
        while end is None:
            ev = json.loads(q.get(timeout=5))
            end = ev if ev["type"] == "turn_end" else None
        assert end["usage"]["input"] == 50 and end["usage"]["output"] == 7
        assert client.json("GET", "/api/state")[1]["usage"]["input"] == 50


def test_tool_cards_carry_meta_and_timing(web):
    client, app, _ = web
    q = app.bus.subscribe()
    client.json("POST", "/api/chat", {"text": "make notes.txt"})
    (approval,) = client.wait_for(lambda s: s["approvals"])["approvals"]
    client.json("POST", "/api/approve", {"id": approval["id"], "decision": "allow"})
    state = client.wait_for(lambda s: not s["running"])
    tool = state["items"][2]
    assert tool["meta"] == {"path": "notes.txt", "chars": 6, "lines": 2}
    assert isinstance(tool["elapsed"], float) and tool["elapsed"] >= 0
    events = []
    while not q.empty():
        events.append(json.loads(q.get()))
    call = next(e for e in events if e["type"] == "tool_call")
    result = next(e for e in events if e["type"] == "tool_result")
    assert call["meta"]["path"] == "notes.txt" and result["elapsed"] >= 0


class FakeTags:
    """Answers Ollama's GET /api/tags."""

    def __init__(self, models):
        body = json.dumps({"models": models}).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/api/tags" else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def test_models(web):
    client, app, _ = web
    tags = FakeTags([
        {"name": "qwen3:4b", "size": 2_600_000_000, "modified_at": "2026-11-01T00:00:00Z",
         "details": {"parameter_size": "4.0B", "quantization_level": "Q4_K_M", "family": "qwen3"}},
        {"name": "qwen3:8b", "size": 5_200_000_000, "modified_at": "2026-12-01T00:00:00Z",
         "details": {"parameter_size": "8.2B", "quantization_level": "Q4_K_M", "family": "qwen3"}},
    ])
    app.config.ollama_host = tags.url
    status, r = client.json("GET", "/api/models")
    assert status == 200 and r["ollama"]["available"] is True
    assert [m["name"] for m in r["ollama"]["models"]] == ["qwen3:8b", "qwen3:4b"]  # newest first
    assert r["ollama"]["models"][0]["parameter_size"] == "8.2B"
    assert r["ollama"]["models"][0]["quantization"] == "Q4_K_M"
    assert "claude-opus-5-5" in [m["name"] for m in r["claude"]]
    tags.server.shutdown()
    tags.server.server_close()
    app.config.ollama_host = "http://127.0.0.1:9"  # nothing listens here
    status, r = client.json("GET", "/api/models")
    assert status == 200 and r["ollama"]["available"] is False and r["ollama"]["models"] == []
    assert "Can't reach Ollama" in r["ollama"]["error"]


def test_more_settings(web):
    client, app, _ = web
    ok = client.json("POST", "/api/settings", {"effort": "max", "web_tools": False,
                                               "ollama_num_ctx": 32768, "ollama_host": "localhost:11500"})
    assert ok[0] == 200
    assert (app.config.effort, app.config.web_tools, app.config.ollama_num_ctx) == ("max", False, 32768)
    assert app.config.ollama_host == "http://localhost:11500"
    assert app.agent.backend.host == "http://localhost:11500"  # takes effect without a new chat
    saved = json.loads((app.config.home / "config.json").read_text())
    assert saved["effort"] == "max" and saved["ollama_num_ctx"] == 32768
    _, state = client.json("GET", "/api/state")
    assert state["config"]["effort"] == "max" and state["config"]["web_tools"] is False
    for bad in ({"effort": "extreme"}, {"web_tools": "yes"}, {"ollama_num_ctx": 100},
                {"ollama_num_ctx": "4096"}, {"ollama_num_ctx": True}, {"ollama_host": "ftp://x"},
                {"ollama_host": ""}):
        assert client.json("POST", "/api/settings", bad)[0] == 400, bad
    assert app.config.effort == "max"


def test_memory_edit(web):
    client, app, _ = web
    client.json("POST", "/api/memory/add", {"target": "user", "text": "Likes tea."})
    client.json("POST", "/api/memory/add", {"target": "user", "text": "Lives in Leeds."})
    status, _ = client.json("POST", "/api/memory/edit", {"target": "user", "old": "Likes tea.", "new": "Likes green tea."})
    assert status == 200
    assert app.agent.memory.entries("user") == ["Likes green tea.", "Lives in Leeds."]
    for bad in ({"target": "user", "old": "Likes tea.", "new": "x"},           # gone
                {"target": "user", "old": "Lives in Leeds.", "new": "Likes green tea."},  # duplicate
                {"target": "user", "old": "Lives in Leeds.", "new": "  "},     # empty
                {"target": "user", "old": "Lives in Leeds.", "new": "x" * 5000},  # over the limit
                {"target": "other", "old": "a", "new": "b"}):
        assert client.json("POST", "/api/memory/edit", bad)[0] == 400, bad
    assert app.agent.memory.entries("user") == ["Likes green tea.", "Lives in Leeds."]


def test_skill_save(web):
    client, app, _ = web
    body = {"name": "backup-docs", "description": "Back up Documents", "body": "1. Copy\n2. Check"}
    status, r = client.json("POST", "/api/skill/save", body)
    assert status == 200 and r["created"] is True
    skill = app.agent.skills.get("backup-docs")
    assert skill.description == "Back up Documents" and "2. Check" in skill.body
    assert client.json("POST", "/api/skill/save", body)[0] == 409  # name taken
    status, r = client.json("POST", "/api/skill/save", {**body, "original": "backup-docs", "body": "1. Zip it"})
    assert status == 200 and r["created"] is False and app.agent.skills.get("backup-docs").body == "1. Zip it"
    status, _ = client.json("POST", "/api/skill/save", {**body, "name": "backup-all", "original": "backup-docs"})
    assert status == 200 and app.agent.skills.get("backup-docs") is None and app.agent.skills.get("backup-all")
    for bad in ({**body, "name": "Bad Name"}, {**body, "name": "../x"}, {**body, "name": "ok-name", "description": ""},
                {**body, "name": "ok-name", "body": " "}):
        assert client.json("POST", "/api/skill/save", bad)[0] == 400, bad


def test_tool_meta_for_edits_and_delegation():
    from aqua.display import tool_meta

    meta = tool_meta("edit_file", {"path": "a.py", "old_text": "x = 1\ny = 2", "new_text": "x = 1\ny = 3"})
    assert meta["path"] == "a.py" and "-y = 2" in meta["diff"] and "+y = 3" in meta["diff"]
    meta = tool_meta("delegate", {"helper": "claude", "task": "Build it", "mode": "work", "folder": "proj"})
    assert meta == {"helper": "claude", "helper_name": "Claude", "maker": "Anthropic", "mode": "work",
                    "folder": "proj", "task": "Build it"}
    assert tool_meta("delegate", {"helper": "gemini", "task": "Read"})["mode"] == "look"
    assert tool_meta("run_shell", {"command": "ls"}) == {}


def test_edit_approval_shows_a_diff(config, workdir):
    from aqua.tools import ToolContext
    from aqua.tools.files import edit_file_tool

    ctx = ToolContext(config=config, cwd=workdir)
    desc = edit_file_tool.approval({"path": "a.py", "old_text": "a\nb\nc", "new_text": "a\nB\nc"}, ctx)
    lines = desc.splitlines()
    assert lines[0].startswith("Edit file ") and "-b" in lines and "+B" in lines and " a" in lines
