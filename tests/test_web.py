from __future__ import annotations

import contextlib
import json
import re
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest

from skein.display import display_items, summarize_args
from skein.session import Session
from skein.web.server import App, make_handler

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
            req.add_header("X-Skein-Token", token)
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
    client = Client(server.server_port)
    client.fake = fake
    try:
        yield client, app, workdir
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
    assert scripts == ["theme.js", "brand.js", "markdown.js", "qr.js", "app.js", "update.js"]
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
    src = (Path(__file__).parent.parent / "skein" / "web" / "static" / "theme.js").read_text()
    harness = (
        "const store = " + json.dumps(stored) + ";\n"
        "const props = {}; const meta = {};\n"
        "globalThis.localStorage = { getItem: (k) => (k in store ? store[k] : null),\n"
        "  setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; },\n"
        "  key: (i) => Object.keys(store)[i] ?? null, get length() { return Object.keys(store).length; } };\n"
        "globalThis.document = { documentElement: { dataset: {}, style: { setProperty: (k, v) => { props[k] = v; } } },\n"
        "  getElementById: (id) => (id === 'themeColor' ? { setAttribute: (k, v) => { meta[k] = v; } } : null) };\n"
        + src
        + "\nconsole.log(JSON.stringify({ data: document.documentElement.dataset, props, meta, store }));\n"
    )
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


def test_theme_script_reads_saved_values():
    """The app saves settings as JSON (with quotes); the early script must still read them."""
    assert _run_theme_js({})["data"] == {"theme": "dark"}
    assert _run_theme_js({"skein-theme": '"light"'})["data"]["theme"] == "light"
    assert _run_theme_js({"skein-theme": "light"})["data"]["theme"] == "light"
    assert "theme" not in _run_theme_js({"skein-theme": '"system"'})["data"]
    collapsed = _run_theme_js({"skein-side": '"collapsed"', "skein-side-w": "320"})
    assert collapsed["data"]["side"] == "collapsed"
    assert collapsed["props"] == {"--side-w": "320px"}
    assert _run_theme_js({"skein-side-w": "9000"})["props"] == {}  # out of range: ignored
    # The browser's bar matches the theme from the first paint.
    assert _run_theme_js({})["meta"] == {"content": "#121715"}
    assert _run_theme_js({"skein-theme": '"light"'})["meta"] == {"content": "#e3e2da"}


def test_theme_script_carries_over_old_names():
    """Settings this browser kept when Skein was called aqua move to the new names."""
    out = _run_theme_js({"aqua-theme": '"light"', "aqua-pins": '["a"]', "skein-tabs": '["b"]', "aqua-tabs": '["old"]',
                         "other": "x"})
    assert out["data"]["theme"] == "light"
    assert out["store"] == {"skein-theme": '"light"', "skein-pins": '["a"]', "skein-tabs": '["b"]', "other": "x"}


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
    for key in ("skein-drafts", "skein-pins", "skein-tabs", "skein-side-w", "skein-wrap"):
        assert f'"{key}"' in js, key
    # Sending while it works queues the message instead of refusing it.
    send = js.split("async function send(text)", 1)[1].split("async function post(text)", 1)[0]
    assert "queue.push({ text, pics })" in send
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
    default = (Path(__file__).parent.parent / "skein" / "web" / "static" / "brand.css").read_text()
    for token in ("--raised", "--bg", "--ink"):
        assert f"{token}:" in default


def test_brand_override(web):
    client, app, _ = web
    brand = app.config.home / "brand"
    brand.mkdir()
    (brand / "brand.css").write_text(":root { --brand: hotpink; }")
    _, _, body = client.call("GET", "/brand.css", token=None)
    assert b"hotpink" in body


def test_silk_look_files(web):
    """The Silk backgrounds and the steel logo are served as pictures the page's CSP allows."""
    client, _, _ = web
    for name in ("silk-light.svg", "silk-dark.svg", "logo-steel.svg", "logo.svg"):
        status, headers, body = client.call("GET", "/" + name, token=None)
        assert status == 200, name
        assert headers.get("Content-Type", "").startswith("image/svg+xml"), name
        assert body.lstrip().startswith(b"<svg") and b"<script" not in body, name
    _, _, page = client.call("GET", "/", token=None)
    assert b'src="logo.svg"' in page  # app.js swaps in the steel one when that accent is on


def test_home_screen_app_files(web):
    """The phone can install Skein: manifest, its icons and the Apple tags are all served."""
    client, _, _ = web
    status, headers, body = client.call("GET", "/manifest.webmanifest", token=None)
    assert status == 200 and headers.get("Content-Type", "").startswith("application/manifest+json")
    manifest = json.loads(body)
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        s, h, b = client.call("GET", "/" + icon["src"], token=None)
        assert s == 200 and b.startswith(b"\x89PNG"), icon["src"]
    s, _, b = client.call("GET", "/apple-touch-icon.png", token=None)
    assert s == 200 and b.startswith(b"\x89PNG")
    _, _, page = client.call("GET", "/", token=None)
    assert b'rel="manifest"' in page and b'apple-mobile-web-app-capable' in page
    # The app outlines every svg for its icons; the QR code must not get that outline or it won't scan.
    css = (Path(__file__).parent.parent / "skein" / "web" / "static" / "app.css").read_text()
    assert ".qr svg {" in css and "stroke: none" in css.split(".qr svg {", 1)[1].split("}", 1)[0]


def test_silk_is_the_default_look_and_a_custom_brand_starts_plain(web):
    """Skein's brand.css asks for Silk; a custom brand.css without --look keeps its own colours."""
    client, app, _ = web
    _, _, css = client.call("GET", "/brand.css", token=None)
    assert b"--look: silk" in css
    _, _, theme = client.call("GET", "/theme.js", token=None)
    assert b"skein-look" in theme and b"steel" in theme and b'"--look"' in theme
    _, _, app_css = client.call("GET", "/app.css", token=None)
    assert b':root[data-look="silk"]' in app_css and b'url("silk-dark.svg")' in app_css
    assert b':root[data-accent="steel"]' in app_css
    brand = app.config.home / "brand"
    brand.mkdir()
    (brand / "brand.css").write_text(":root { --brand: hotpink; }")
    _, _, css = client.call("GET", "/brand.css", token=None)
    assert b"--look" not in css


def test_a_custom_logo_also_stands_in_for_the_steel_one(web):
    client, app, _ = web
    brand = app.config.home / "brand"
    brand.mkdir()
    (brand / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><!-- mine --></svg>')
    for name in ("logo.svg", "logo-steel.svg"):
        _, _, body = client.call("GET", "/" + name, token=None)
        assert b"mine" in body, name


def test_tab_icon_address_changes_with_the_icon(web):
    """Browsers keep tab icons after the file changes, so the page names it by its contents."""
    client, app, _ = web
    _, _, page = client.call("GET", "/", token=None)
    first = re.search(rb'href="favicon.png\?v=([0-9a-f]{10})"', page)
    assert first
    assert client.call("GET", "/favicon.png?v=" + first.group(1).decode(), token=None)[0] == 200
    brand = app.config.home / "brand"
    brand.mkdir()
    (brand / "favicon.png").write_bytes(b"\x89PNG other picture")
    _, _, page = client.call("GET", "/", token=None)
    second = re.search(rb'href="favicon.png\?v=([0-9a-f]{10})"', page)
    assert second and second.group(1) != first.group(1)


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
    assert state["items"] == [{"kind": "user", "text": "Old chat", "msg": 0}]


def test_display_items_pairs_tools_with_results():
    messages = [
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "Check the folder first.", "signature": "sig"},
            {"type": "text", "text": "Looking."},
            {"type": "tool_use", "id": "t1", "name": "run_shell", "input": {"command": "ls"}},
            {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "skein"}},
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
    # The reasoning stays with the reply it led to, not as a separate message.
    assert items[1] == {"kind": "assistant", "text": "Looking.", "thinking": "Check the folder first.", "msg": 1}
    assert "sig" not in json.dumps(items)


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
    from skein.session import Session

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
    assert "## You\n\nmake notes.txt" in md and "## Skein" in md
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

    from skein.web.server import display_path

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
    from skein.display import tool_meta

    meta = tool_meta("edit_file", {"path": "a.py", "old_text": "x = 1\ny = 2", "new_text": "x = 1\ny = 3"})
    assert meta["path"] == "a.py" and "-y = 2" in meta["diff"] and "+y = 3" in meta["diff"]
    meta = tool_meta("delegate", {"helper": "claude", "task": "Build it", "mode": "work", "folder": "proj"})
    assert meta == {"helper": "claude", "helper_name": "Claude", "maker": "Anthropic", "mode": "work",
                    "folder": "proj", "task": "Build it"}
    assert tool_meta("delegate", {"helper": "gemini", "task": "Read"})["mode"] == "look"
    assert tool_meta("run_shell", {"command": "ls"}) == {}


def test_edit_approval_shows_a_diff(config, workdir):
    from skein.tools import ToolContext
    from skein.tools.files import edit_file_tool

    ctx = ToolContext(config=config, cwd=workdir)
    desc = edit_file_tool.approval({"path": "a.py", "old_text": "a\nb\nc", "new_text": "a\nB\nc"}, ctx)
    lines = desc.splitlines()
    assert lines[0].startswith("Edit file ") and "-b" in lines and "+B" in lines and " a" in lines


# ---- v3: undo, files, pictures, search, page state, live output -------------------

import base64  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode("ascii")
AND_THEN = [[chunk("Okay."), final()]]


def _events(q):
    out = []
    while not q.empty():
        out.append(json.loads(q.get()))
    return out


def _chat(client, text, **extra):
    status, r = client.json("POST", "/api/chat", {"text": text, **extra})
    assert status == 200, r
    return client.wait_for(lambda s: not s["running"])


def test_undo_a_change(config, workdir):
    config.approvals = "auto"
    with running_app(config, workdir, WRITE_NOTES + AND_THEN) as (client, app, _):
        state = _chat(client, "make notes.txt")
        tool = state["items"][2]
        assert tool["undo"] == "ready" and tool["id"]
        assert (workdir / "notes.txt").read_text() == "hello\n"

        assert client.json("POST", "/api/revert", {"id": tool["id"]})[0] == 200
        assert not (workdir / "notes.txt").exists()  # it was new, so undo removes it
        assert client.json("GET", "/api/state")[1]["items"][2]["undo"] == "reverted"
        assert client.json("POST", "/api/revert", {"id": tool["id"]})[0] == 400  # already undone
        assert client.json("POST", "/api/revert", {"id": "nope"})[0] == 400
        assert client.json("POST", "/api/revert", {})[0] == 400

        # the model hears about it with the next message, and the page shows a notice
        state = _chat(client, "thanks")
        first = app.agent.session.messages[-2]["content"]
        assert any("undid your change" in b.get("text", "") for b in first)
        assert any(i["kind"] == "notice" for i in state["items"])
        assert [i["text"] for i in state["items"] if i["kind"] == "user"][-1] == "thanks"
        assert app.pending_notes == []


def test_undo_asks_before_throwing_away_later_changes(config, workdir):
    config.approvals = "auto"
    (workdir / "notes.txt").write_text("mine\n")
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        tool = _chat(client, "make notes.txt")["items"][2]
        (workdir / "notes.txt").write_text("edited by hand\n")
        status, r = client.json("POST", "/api/revert", {"id": tool["id"]})
        assert status == 409 and r["changed"] is True
        assert (workdir / "notes.txt").read_text() == "edited by hand\n"
        assert client.json("POST", "/api/revert", {"id": tool["id"], "force": True})[0] == 200
        assert (workdir / "notes.txt").read_text() == "mine\n"


def test_deleting_a_chat_deletes_its_copies(config, workdir):
    config.approvals = "auto"
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        _chat(client, "make notes.txt")
        backups = app.agent.checkpoints.dir
        assert list(backups.glob("*.json"))
        client.json("POST", "/api/session/delete", {"id": app.agent.session.id})
        assert not backups.exists()


def test_file_preview(web):
    client, app, workdir = web
    (workdir / "a.txt").write_text("hello\n")
    (workdir / "pic.png").write_bytes(base64.b64decode(PNG))
    (workdir / "blob.dat").write_bytes(b"ab\0cd")
    (workdir / "sub").mkdir()
    (workdir / "sub" / "x.md").write_text("x")

    def get(path):
        return client.json("GET", "/api/file?path=" + urllib.parse.quote(path))

    status, r = get("a.txt")
    assert status == 200 and r["kind"] == "text" and r["text"] == "hello\n" and r["truncated"] is False
    assert r["path"] == str((workdir / "a.txt").resolve())
    assert get("`a.txt`")[1]["kind"] == "text"  # pasted with its backticks
    assert get(str(workdir / "a.txt"))[1]["name"] == "a.txt"
    r = get("pic.png")[1]
    assert r["kind"] == "image" and r["data"].startswith("data:image/png;base64,")
    assert get("blob.dat")[1]["kind"] == "binary"
    r = get("sub")[1]
    assert r["kind"] == "folder" and r["entries"] == ["x.md"]
    assert get("missing.txt")[0] == 404
    assert get("")[0] == 400
    assert client.call("GET", "/api/file?path=a.txt", token=None)[0] == 401


def test_open_and_reveal_files(web, monkeypatch):
    from skein.web import server

    client, app, workdir = web
    launched = []
    monkeypatch.setattr(server, "_launch", lambda p, select=False: launched.append((p.name, select)))
    (workdir / "report.pdf").write_text("%PDF")
    (workdir / "setup.exe").write_text("MZ")
    (workdir / "run.sh").write_text("echo hi")

    assert client.json("POST", "/api/file/open", {"path": "report.pdf", "action": "open"})[0] == 200
    # programs and scripts are never opened, only shown in their folder
    assert client.json("POST", "/api/file/open", {"path": "setup.exe", "action": "open"})[0] == 400
    assert client.json("POST", "/api/file/open", {"path": "run.sh", "action": "open"})[0] == 400
    assert client.json("POST", "/api/file/open", {"path": str(workdir), "action": "open"})[0] == 400
    assert client.json("POST", "/api/file/open", {"path": "setup.exe", "action": "reveal"})[0] == 200
    assert client.json("POST", "/api/file/open", {"path": "report.pdf", "action": "run"})[0] == 400
    assert client.json("POST", "/api/file/open", {"path": "gone.pdf", "action": "open"})[0] == 404
    assert launched == [("report.pdf", False), ("setup.exe", True)]


def test_chat_with_pictures(config, workdir):
    replies = [[chunk("A tiny picture."), final()], [chunk("Still a picture."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        state = _chat(client, "", images=[{"media_type": "image/png", "data": PNG}])
        assert state["items"][0] == {"kind": "user", "text": "", "msg": 0, "images": 1}
        assert state["session"]["title"] == "Image"
        sent = client.fake.requests[-1]["messages"]
        assert [m for m in sent if m["role"] == "user"][-1]["images"] == [PNG]

        status, headers, raw = client.call("GET", f"/api/image?msg=0&n=0&s={app.agent.session.id}")
        assert status == 200 and raw == base64.b64decode(PNG)
        assert headers["Content-Type"] == "image/png" and "private" in headers["Cache-Control"]
        assert client.call("GET", "/api/image?msg=0&n=1")[0] == 404
        assert client.call("GET", "/api/image?msg=9&n=0")[0] == 404
        assert client.call("GET", "/api/image?msg=x&n=0")[0] == 404
        assert client.call("GET", "/api/image?msg=0&n=0&s=../x")[0] == 404

        # trying again keeps the picture
        assert client.json("POST", "/api/retry", {})[0] == 200
        client.wait_for(lambda s: not s["running"] and s["items"][-1].get("text") == "Still a picture.")
        assert app.agent.session.messages[0]["content"][0]["type"] == "image"


def test_pictures_are_checked(web):
    client, _, _ = web

    def send(images):
        return client.json("POST", "/api/chat", {"text": "look", "images": images})[0]

    assert send([{"media_type": "image/bmp", "data": PNG}]) == 400
    assert send([{"media_type": "image/png", "data": "not base64!"}]) == 400
    assert send([{"media_type": "image/png"}]) == 400
    assert send("picture") == 400
    assert send([{"media_type": "image/png", "data": PNG}] * 9) == 400
    big = base64.b64encode(b"\0" * 5_000_001).decode("ascii")
    assert send([{"media_type": "image/png", "data": big}]) == 400
    assert client.json("POST", "/api/chat", {"text": " ", "images": []})[0] == 400


def test_big_bodies_are_refused(web):
    client, _, _ = web
    status, _, _ = client.call("POST", "/api/ui", {"drafts": {"a": "x" * 1_100_000}})
    assert status == 413


def test_search_inside_chats(web):
    client, app, _ = web
    _save_session(app, "20260101-000000-aaaaaa", "Garden", text="Plan the **pineapple** beds in `garden.md`")
    _save_session(app, "20260101-000000-bbbbbb", "Pineapple ideas", text="nothing here")
    _save_session(app, "20260101-000000-cccccc", "Taxes", text="numbers")
    status, r = client.json("GET", "/api/search?q=" + urllib.parse.quote("  PINEAPPLE "))
    assert status == 200
    by_id = {x["id"]: x for x in r["results"]}
    assert set(by_id) == {"20260101-000000-aaaaaa", "20260101-000000-bbbbbb"}
    assert by_id["20260101-000000-aaaaaa"]["match"] == "Plan the pineapple beds in garden.md"
    assert by_id["20260101-000000-bbbbbb"]["match"] == ""  # matched its title
    assert client.json("GET", "/api/search?q=p")[1]["results"] == []
    assert client.call("GET", "/api/search?q=pineapple", token=None)[0] == 401


def test_page_state_is_kept_in_skein_home(web):
    client, app, _ = web
    assert client.json("GET", "/api/state")[1]["ui"] == {}
    status, r = client.json("POST", "/api/ui", {"pins": ["a"], "drafts": {"a": "half a thought"}})
    assert status == 200 and r["ui"] == {"pins": ["a"], "drafts": {"a": "half a thought"}}
    client.json("POST", "/api/ui", {"tabs": ["a", "b"]})
    saved = json.loads((app.config.home / "ui-state.json").read_text())
    assert saved == {"pins": ["a"], "drafts": {"a": "half a thought"}, "tabs": ["a", "b"]}
    assert client.json("GET", "/api/state")[1]["ui"]["tabs"] == ["a", "b"]
    assert client.json("POST", "/api/ui", {"theme": "dark"})[0] == 400
    assert client.json("POST", "/api/ui", {"pins": "a"})[0] == 400
    assert client.json("POST", "/api/ui", {"drafts": []})[0] == 400

    # a broken file is ignored, not fatal
    (app.config.home / "ui-state.json").write_text("{nope")
    assert client.json("GET", "/api/state")[1]["ui"] == {}


def test_deleting_a_chat_forgets_its_pins_and_drafts(web):
    client, app, _ = web
    s = _save_session(app, "20260101-000000-aaaaaa", "Old")
    client.json("POST", "/api/ui", {"pins": [s.id, "x"], "tabs": [s.id], "drafts": {s.id: "hi", "x": "y"}})
    client.json("POST", "/api/session/delete", {"id": s.id})
    assert client.json("GET", "/api/state")[1]["ui"] == {"pins": ["x"], "tabs": [], "drafts": {"x": "y"}}


def test_live_command_output(config, workdir):
    config.approvals = "auto"
    replies = [
        [chunk(tool_calls=[{"function": {"name": "run_shell", "arguments": {"command": "echo one; echo two"}}}]),
         final()],
        [chunk("Ran it."), final()],
    ]
    with running_app(config, workdir, replies) as (client, app, _):
        q = app.bus.subscribe()
        _chat(client, "run it")
        events = _events(q)
        call = next(e for e in events if e["type"] == "tool_call")
        live = "".join(e["delta"] for e in events if e["type"] == "tool_output")
        result = next(e for e in events if e["type"] == "tool_result")
        assert "one\ntwo" in live
        assert all(e["id"] == call["id"] for e in events if e["type"] == "tool_output")
        assert result["id"] == call["id"] and not result.get("undo")  # a command has nothing to undo
        # live output comes before the result
        kinds = [e["type"] for e in events]
        assert kinds.index("tool_output") < kinds.index("tool_result")


def test_context_meter(config, workdir):
    with running_app(config, workdir, [[chunk("Hi."), final()]]) as (client, app, _):
        state = client.json("GET", "/api/state")[1]
        assert state["context"]["tokens"] == 0 and state["context"]["limit"] > 0
        assert state["price"] is None  # local models are free
        q = app.bus.subscribe()
        _chat(client, "hello")
        end = next(e for e in _events(q) if e["type"] == "turn_end")
        assert end["context"] == 57
        assert client.json("GET", "/api/state")[1]["context"]["tokens"] == 57


def test_price_for_claude_models(web):
    client, app, _ = web
    app.config.provider = "anthropic"
    app.config.model = "claude-opus-5-5"
    state = client.json("GET", "/api/state")[1]
    assert state["price"] == [4, 20, 0.2, 5] and state["context"]["limit"] == 1_000_000


def test_each_chat_keeps_its_folder(web, tmp_path):
    client, app, _ = web
    a, b = tmp_path / "ProjectA", tmp_path / "ProjectB"
    a.mkdir()
    b.mkdir()
    assert client.json("POST", "/api/cwd", {"path": str(a)})[0] == 200
    first = app.agent.session
    first.title = "In A"
    first.messages = [{"role": "user", "content": "hi"}]
    first.save()
    assert json.loads(first.path.read_text())["cwd"] == str(a.resolve())

    client.json("POST", "/api/new", {})
    client.json("POST", "/api/cwd", {"path": str(b)})
    assert client.json("GET", "/api/state")[1]["cwd"] == str(b.resolve())
    client.json("POST", "/api/resume", {"id": first.id})
    assert client.json("GET", "/api/state")[1]["cwd"] == str(a.resolve())
    assert f"Working directory: {a.resolve()}" in app.agent.session.system


def test_older_chats_find_their_folder(config, tmp_path):
    from skein.session import Session, folder_from_prompt

    assert folder_from_prompt("x\n- Working directory: C:\\Users\\me\\Docs\n- y") == "C:\\Users\\me\\Docs"
    assert folder_from_prompt("nothing") == ""
    s = Session(config, "20260101-000000-aaaaaa")
    s.messages = [{"role": "user", "content": "hi"}]
    s.save()
    data = json.loads(s.path.read_text())
    del data["cwd"]
    data["system"] = f"- Working directory: {tmp_path}"
    s.path.write_text(json.dumps(data))
    assert Session.load(config, s.id).cwd == str(tmp_path)


def test_session_saves_the_model_in_use(config):
    from skein.session import Session

    config.provider = "ollama"
    config.ollama_model = "qwen3:8b"
    s = Session(config, "20260101-000000-aaaaaa")
    s.save()
    data = json.loads(s.path.read_text())
    assert data["model"] == config.active_model == "qwen3:8b" and data["provider"] == "ollama"


def test_app_prompt_says_markdown_is_shown(web, memory, skills, workdir):
    from skein.prompt import build_system_prompt

    _, app, _ = web
    assert "renders headings" in app.agent.session.system
    assert "renders headings" not in build_system_prompt(memory, skills, workdir)


def test_local_reasoning_is_kept(config, workdir):
    config.show_thinking = True
    thought = {"model": "qwen3:8b", "message": {"role": "assistant", "content": "", "thinking": "Check the folder."},
               "done": False}
    replies = [[thought, chunk("All good."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        state = _chat(client, "check")
        # A local model wrote it, so it can be rated (and teach your own model).
        assert state["items"][1] == {"kind": "assistant", "text": "All good.", "thinking": "Check the folder.",
                                     "msg": 1, "local": True}
        assert app.agent.session.thinking == {"1": "Check the folder."}
        assert app.agent.session.authors == {"1": "ollama:qwen3:8b"}
        # and it is still there after reopening the chat
        sid = app.agent.session.id
        client.json("POST", "/api/new", {})
        client.json("POST", "/api/resume", {"id": sid})
        assert client.json("GET", "/api/state")[1]["items"][1]["thinking"] == "Check the folder."


def test_drop_from_prunes_reasoning(config):
    from skein.session import NOTE_PREFIX, Session, user_text

    s = Session(config, "20260101-000000-aaaaaa")
    s.messages = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                  {"role": "user", "content": "c"}, {"role": "assistant", "content": "d"}]
    s.thinking = {"1": "x", "3": "y"}
    s.drop_from(2)
    assert len(s.messages) == 2 and s.thinking == {"1": "x"}
    assert user_text([{"type": "text", "text": NOTE_PREFIX + "hi)"}, {"type": "text", "text": "typed"}]) == "typed"
    assert user_text([{"type": "tool_result", "tool_use_id": "t", "content": "x"}]) is None


# -- Telegram/Discord, scheduled tasks and customising ------------------------------------


def test_connections_api(web):
    client, app, _ = web
    status, data = client.json("GET", "/api/gateway")
    assert status == 200 and data["configured"] == {"telegram": False, "discord": False}
    status, err = client.json("POST", "/api/gateway/token", {"platform": "telegram", "token": "not a token"})
    assert status == 400 and "BotFather" in err["error"]
    token = "123456789:" + "A" * 35
    status, data = client.json("POST", "/api/gateway/token", {"platform": "telegram", "token": f"  {token}\n"})
    assert status == 200 and data["configured"]["telegram"] is True
    assert token not in json.dumps(data)  # the page never sees the token
    assert app.background.gateway.store.token("telegram") == token
    assert client.json("POST", "/api/gateway/token", {"platform": "slack", "token": "x"})[0] == 400
    # Someone asks to talk to Skein; you allow them from the app.
    code, _ = app.background.gateway.store.request("telegram", "42", "Sam", "42")
    _, data = client.json("GET", "/api/gateway")
    assert data["pending"] == [{"platform": "telegram", "name": "Sam", "code": code, "at": data["pending"][0]["at"]}]
    assert client.json("POST", "/api/gateway/allow", {"code": "000000" if code != "000000" else "111111"})[0] == 400
    _, data = client.json("POST", "/api/gateway/allow", {"code": code})
    assert data["allowed"] == [{"platform": "telegram", "user_id": "42", "name": "Sam"}] and data["pending"] == []
    _, data = client.json("POST", "/api/gateway/forget", {"platform": "telegram", "user_id": "42"})
    assert data["allowed"] == []
    _, data = client.json("POST", "/api/gateway/remove", {"platform": "telegram"})
    assert data["configured"]["telegram"] is False


def test_schedules_api(web):
    client, app, _ = web
    status, check = client.json("POST", "/api/schedule/check", {"when": "weekdays at 9am"})
    assert status == 200 and check["describe"] == "weekdays at 9am" and check["next_run"]
    status, err = client.json("POST", "/api/schedule/check", {"when": "sometime"})
    assert status == 400 and "every day at 8am" in err["error"]
    status, data = client.json("POST", "/api/schedule/save", {"name": "News", "prompt": "Summarise the news",
                                                              "when": "every day at 8am", "deliver": "app"})
    assert status == 200 and data["jobs"][0]["describe"] == "every day at 8am" and data["jobs"][0]["enabled"]
    assert data["targets"] == [{"value": "app", "label": "The app"}]
    job = data["jobs"][0]
    _, data = client.json("POST", "/api/schedule/save", {"id": job["id"], "name": "News", "prompt": "Just headlines",
                                                         "when": "every day at 7am", "deliver": "app"})
    assert data["jobs"][0]["prompt"] == "Just headlines" and data["jobs"][0]["describe"] == "every day at 7am"
    _, data = client.json("POST", "/api/schedule/toggle", {"id": job["id"], "enabled": False})
    assert data["jobs"][0]["enabled"] is False
    assert client.json("POST", "/api/schedule/save", {"prompt": "", "when": "at 9am"})[0] == 400
    assert client.json("POST", "/api/schedule/save", {"prompt": "x", "when": "at 9am", "deliver": "email"})[0] == 400
    _, data = client.json("POST", "/api/schedule/delete", {"id": job["id"]})
    assert data["jobs"] == []
    assert client.json("POST", "/api/schedule/run", {"id": "nope"})[0] == 400


def test_customising(web):
    client, app, _ = web
    _, state = client.json("GET", "/api/state")
    assert state["config"]["personality"] == "default" and "teacher" in state["personalities"]
    assert "recall" in state["tool_groups"] and state["config"]["soul"] == ""
    assert client.json("POST", "/api/settings", {"personality": "pirate"})[0] == 400
    assert client.json("POST", "/api/settings", {"disabled_tools": ["shell", "lasers"]})[0] == 400
    assert client.json("POST", "/api/settings", {"quick_commands": {"new": "x"}})[0] == 400
    assert client.json("POST", "/api/settings", {"quick_commands": {"bad name!": "x"}})[0] == 400
    assert client.json("POST", "/api/settings", {"soul": "x" * 5000})[0] == 400
    status, _ = client.json("POST", "/api/settings", {
        "personality": "friendly", "disabled_tools": ["team", "shell", "team"],
        "quick_commands": {"/Standup": " Summarise yesterday "}, "soul": "Call me Captain."})
    assert status == 200
    _, state = client.json("GET", "/api/state")
    c = state["config"]
    assert c["personality"] == "friendly" and c["disabled_tools"] == ["shell", "team"]
    assert c["quick_commands"] == {"standup": "Summarise yesterday"} and c["soul"] == "Call me Captain."
    assert json.loads((app.config.home / "config.json").read_text())["personality"] == "friendly"
    # A new chat uses them: no shell tool, the personality and your instructions in its prompt.
    client.json("POST", "/api/new", {})
    assert "Call me Captain." in app.agent.session.system and "warm and encouraging" in app.agent.session.system
    assert "run_shell" not in [d["name"] for d in app.agent.registry.definitions()]
    client.json("POST", "/api/settings", {"soul": ""})
    assert not app.config.soul_path.exists()


def test_chats_from_telegram_are_marked(web):
    client, app, _ = web
    s = Session(app.config)
    s.title, s.source = "From my phone", "telegram"
    s.messages = [{"role": "user", "content": "hi"}]
    s.save()
    _, state = client.json("GET", "/api/state")
    row = next(r for r in state["sessions"] if r["id"] == s.id)
    assert row["source"] == "telegram"


# -- rating replies, questions, the setup check and your own model ------------------------------


def test_rating_replies_makes_training_examples(config, workdir):
    from skein import training

    config.approvals = "auto"
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        state = _chat(client, "make notes.txt")
        reply = state["items"][-1]
        assert reply["local"] and reply["msg"] == 3 and "rating" not in reply
        sid = app.agent.session.id
        assert client.json("POST", "/api/rate", {"session": sid, "index": 0, "value": 1})[0] == 400  # not a reply
        assert client.json("POST", "/api/rate", {"session": sid, "index": 3, "value": 5})[0] == 400
        assert client.json("POST", "/api/rate", {"session": sid, "index": 3, "value": 1}) == (200, {"ok": True, "value": 1})
        assert client.json("GET", "/api/state")[1]["items"][-1]["rating"] == 1
        # A chat with Claude: liked, but never used for training.
        claude = Session(config)
        claude.system = "sys"
        claude.messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": [{"type": "text", "text": "Hello!"}]}]
        claude.authors = {"1": "anthropic:some-claude-model"}
        claude.save()
        assert client.json("POST", "/api/rate", {"session": claude.id, "index": 1, "value": 1})[0] == 200
        path, got = training.export(config)
        assert got.summary() == {"examples": 1, "liked": 2, "from_claude": 1, "disliked": 0, "chats": 1}
        (ex,) = [json.loads(line) for line in path.read_text().splitlines()]
        assert ex["prompt"][0]["role"] == "system" and ex["prompt"][-1] == {"role": "user", "content": "make notes.txt"}
        roles = [m["role"] for m in ex["completion"]]
        assert roles == ["assistant", "tool", "assistant"]
        assert ex["completion"][0]["tool_calls"][0]["function"]["name"] == "write_file"
        assert ex["completion"][-1]["content"] == "Done, notes.txt says hello."
        assert ex["model"] == "qwen3:8b" and any(t["function"]["name"] == "write_file" for t in ex["tools"])
        # Taking the 👍 back removes it.
        client.json("POST", "/api/rate", {"session": sid, "index": 3, "value": 0})
        assert training.collect(config).summary()["examples"] == 0
        model = client.json("GET", "/api/model")[1]
        assert model["examples"]["from_claude"] == 1 and model["min_examples"] == 20 and model["busy"] == ""
        assert model["suggested_base"] in model["bases"]
        # Training needs enough examples first.
        status, r = client.json("POST", "/api/model/train", {"base": "Qwen/Qwen3-0.6B"})
        assert status == 400 and "at least 20" in r["error"]
        assert client.json("POST", "/api/model/train", {"base": "nope"})[0] == 400
        assert client.json("POST", "/api/model/use", {"name": "bad name;"})[0] == 400


def test_questions_in_the_app(config, workdir):
    replies = [[chunk(tool_calls=[{"function": {"name": "ask_user", "arguments": {"question": "Tabs or spaces?",
                                                                                  "choices": ["Tabs", "Spaces"]}}}]), final()],
               [chunk("Spaces, then."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        client.json("POST", "/api/chat", {"text": "set up the editor"})
        state = client.wait_for(lambda s: s["questions"])
        (q,) = state["questions"]
        assert q["question"] == "Tabs or spaces?" and q["choices"] == ["Tabs", "Spaces"]
        assert client.json("POST", "/api/answer", {"id": q["id"], "answer": "  "})[0] == 400
        assert client.json("POST", "/api/answer", {"id": "nope", "answer": "x"})[0] == 404
        assert client.json("POST", "/api/answer", {"id": q["id"], "answer": "Spaces"})[0] == 200
        state = client.wait_for(lambda s: not s["running"])
        assert state["items"][-1]["text"] == "Spaces, then." and not state["questions"]
        assert "The user answered: Spaces" in json.dumps(client.fake.requests[-1]["messages"])


def test_setup_check_and_voice_state(web):
    client, app, _ = web
    status, r = client.json("GET", "/api/doctor")
    assert status == 200 and r["checks"][0]["name"] == "Python"
    assert any(c["name"] == "Ollama" for c in r["checks"])  # the fake one doesn't list models: reported, not raised
    status, g = client.json("GET", "/api/gateway")
    assert status == 200 and "voice" in g and g["voice_installing"] is False


def test_model_test_run_from_the_app(web, monkeypatch):
    """The Test run button trains briefly without any lessons, and says when it passed."""
    from skein import own_model

    client, _, _ = web
    started, release = threading.Event(), threading.Event()
    seen = []

    def fake_train(config, opts, say, progress):
        seen.append(opts)
        started.set()
        release.wait(5)
        return ""

    monkeypatch.setattr(own_model, "train", fake_train)
    status, state = client.json("GET", "/api/model")
    assert status == 200 and any(c["name"] == "Disk space" for c in state["checks"])
    assert state["name"] == "loom" and "skein" in state["old_names"]  # older copies still count as yours
    status, state = client.json("POST", "/api/model/train", {"test": True})
    assert status == 200 and state["busy"] == "test"
    assert started.wait(5) and seen[0].test and seen[0].base == ""
    release.set()
    for _ in range(50):
        state = client.json("GET", "/api/model")[1]
        if not state["busy"]:
            break
        time.sleep(0.05)
    assert state["log"][-1].startswith("Test passed")


def test_steps_running_side_by_side_keep_their_own_output():
    """Two helpers at once: each card gets its own live output and its own time."""
    from types import SimpleNamespace

    from skein.web.server import WebUI

    events = []
    bus = SimpleNamespace(emit=lambda kind, **kw: events.append((kind, kw)))
    agent = SimpleNamespace(current_tool_id="", last_tool_id="", last_undoable=False)
    ui = WebUI(SimpleNamespace(bus=bus, agent=agent))
    for tool_id in ("a", "b"):
        agent.current_tool_id = tool_id
        ui.tool_call("delegate", {"helper": "claude", "task": "x"})
    ui.tool_progress_for("a", "from a\n")
    ui.tool_progress_for("b", "from b\n")
    time.sleep(0.25)  # the batch timer sends what's waiting
    ui._flush()
    out = {}
    for kind, kw in events:
        if kind == "tool_output":
            out[kw["id"]] = out.get(kw["id"], "") + kw["delta"]
    assert out == {"a": "from a\n", "b": "from b\n"}
    time.sleep(0.05)
    agent.last_tool_id = "b"
    ui.tool_result("delegate", "b done", False)
    agent.last_tool_id = "a"
    ui.tool_result("delegate", "a done", False)
    results = [kw for kind, kw in events if kind == "tool_result"]
    assert [r["id"] for r in results] == ["b", "a"] and all(r["elapsed"] >= 0.25 for r in results)


def test_billing_page_and_monthly_limit(web):
    from skein import billing

    client, app, _ = web
    billing.record_request(app.config, session_id=app.agent.session.id, source="app",
                           model="claude-sonnet-5-5", usage={"input": 1_000_000, "output": 0})
    app.agent.session.title = "Groceries"
    billing.record_helper(app.config, helper="gemini", ok=True, seconds=120)
    status, b = client.json("GET", "/api/billing")
    assert status == 200 and b["today"] == 2 and b["month"] == 2 and b["limit"] == 0
    assert b["chats"][0]["label"] == "Groceries" and b["models"][0]["label"] == "Sonnet 5.5"
    assert b["helpers"][0]["helper"] == "gemini" and len(b["days"]) == 30

    assert client.json("POST", "/api/settings", {"monthly_limit": 25})[0] == 200
    assert app.config.monthly_limit == 25
    assert json.loads((app.config.home / "config.json").read_text())["monthly_limit"] == 25
    assert client.json("GET", "/api/state")[1]["config"]["monthly_limit"] == 25
    for bad in (-1, "20", True, 10**9):
        assert client.json("POST", "/api/settings", {"monthly_limit": bad})[0] == 400
    assert client.json("POST", "/api/settings", {"monthly_limit": 0})[0] == 200
    assert app.config.monthly_limit == 0


def test_edit_an_earlier_message(config, workdir):
    replies = [[chunk("Paris."), final()], [chunk("Berlin."), final()], [chunk("Madrid."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        client.json("POST", "/api/chat", {"text": "Capital of France?"})
        client.wait_for(lambda s: not s["running"] and len(s["items"]) == 2)
        client.json("POST", "/api/chat", {"text": "And Germany?"})
        state = client.wait_for(lambda s: not s["running"] and len(s["items"]) == 4)
        first = state["items"][0]
        assert first["kind"] == "user" and first["msg"] == 0
        for bad in (1, 99, -1, True, "0"):  # a reply, out of range, not a number
            assert client.json("POST", "/api/retry", {"text": "x", "index": bad})[0] == 400
        assert client.json("POST", "/api/retry", {"text": "Capital of Spain?", "index": 0})[0] == 200
        state = client.wait_for(lambda s: not s["running"] and s["items"][-1]["text"] == "Madrid.")
        assert [i["text"] for i in state["items"]] == ["Capital of Spain?", "Madrid."]


def test_archived_chats_and_projects_are_kept_and_forgotten(web):
    client, app, _ = web
    s = _save_session(app, "20260101-000000-aaaaaa", "Old")
    status, r = client.json("POST", "/api/ui", {"archived": [s.id, "x"], "projects": {s.id: "House move", "x": "Work"}})
    assert status == 200 and r["ui"]["projects"][s.id] == "House move"
    assert client.json("POST", "/api/ui", {"archived": {"a": 1}})[0] == 400
    assert client.json("POST", "/api/ui", {"projects": ["a"]})[0] == 400
    client.json("POST", "/api/session/delete", {"id": s.id})
    ui = client.json("GET", "/api/state")[1]["ui"]
    assert ui["archived"] == ["x"] and ui["projects"] == {"x": "Work"}


def test_skein_account_and_the_hosted_model(config, workdir, tmp_path, monkeypatch):
    """Add a key, switch to the Skein model on Skein Cloud, chat, and see the allowance go down."""
    from skein import host as H

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-used")
    replies = [[chunk("Hello from the Skein model."), final()]]
    with running_app(config, workdir, replies) as (client, app, _):
        status, a = client.json("GET", "/api/account")
        assert status == 200 and a["open"] is False and a["has_key"] is False

        settings = json.loads(json.dumps(H.DEFAULTS))
        settings.update(ollama=client.fake.url, polar={"organization_id": "org", "api": "x"})
        settings["plans"] = [{"name": "Free", "benefit_id": "b-free", "daily_tokens": 100_000, "claude_dollars": 0}]
        good = {"free-key-1234": {"status": "granted", "organization_id": "org", "benefit_id": "b-free"}}
        hst = H.Host(settings, H.Ledger(tmp_path / "host.db"), check=lambda s, k: good.get(k))
        cloud = ThreadingHTTPServer(("127.0.0.1", 0), H.make_handler(hst))
        threading.Thread(target=cloud.serve_forever, daemon=True).start()
        try:
            app.config.skein_cloud = f"http://127.0.0.1:{cloud.server_address[1]}"
            # The page offers the Skein model, but there's no key yet.
            assert client.json("GET", "/api/account")[1]["open"] is True
            status, err = client.json("POST", "/api/account", {"key": "wrong-key"})
            assert status == 400 and "isn't valid" in err["error"]
            assert client.json("POST", "/api/account", {"key": "has spaces"})[0] == 400
            status, a = client.json("POST", "/api/account", {"key": "free-key-1234"})
            assert status == 200 and a["has_key"] and a["key_hint"] == "…1234"
            assert a["usage"]["plan"] == "Free" and a["usage"]["allowance"] == 100_000
            assert "free-key-1234" not in json.dumps(client.json("GET", "/api/account")[1])
            assert "free-key-1234" not in json.dumps(client.json("GET", "/api/state")[1])

            # Switch to the Skein model and chat through Skein Cloud.
            assert client.json("POST", "/api/settings", {"provider": "skein"})[0] == 200
            state = client.json("GET", "/api/state")[1]
            assert state["config"]["provider"] == "skein" and state["config"]["model"] == "skein"
            assert state["context"]["limit"] == 16384
            client.json("POST", "/api/chat", {"text": "hi"})
            state = client.wait_for(lambda s: not s["running"] and len(s["items"]) == 2)
            assert "Hello from the Skein model." in json.dumps(state["items"][-1])
            assert client.fake.requests[-1]["model"] == "loom"
            assert client.json("GET", "/api/account")[1]["usage"]["used"] > 0
            # Free plans don't include Claude: nothing to switch on, but the setting itself saves.
            assert client.json("POST", "/api/settings", {"claude_from_plan": True})[0] == 200
            assert app.config.claude_from_plan is True

            # Forget the key: back to Claude with your own account.
            status, a = client.json("POST", "/api/account", {"forget": True})
            assert status == 200 and not a["has_key"]
            assert app.config.provider == "anthropic" and app.config.claude_from_plan is False
            assert not (app.config.home / "account.json").exists()
        finally:
            cloud.shutdown()
            cloud.server_close()


def test_model_trains_by_itself_at_night(web, monkeypatch):
    """With the switch on, the app starts training by itself, and keeps what happened for the page."""
    import datetime as dt

    from skein import auto_train, own_model, training

    client, app, _ = web
    lessons = training.Collected(examples=[{}] * 24)
    monkeypatch.setattr(training, "collect", lambda _config: lessons)
    monkeypatch.setattr(own_model, "detect_hardware", lambda: own_model.Hardware("nvidia", "RTX 4080", 16))
    trained = []
    monkeypatch.setattr(own_model, "train", lambda config, opts, say, progress: trained.append(opts) or "loom")
    night = dt.datetime.now().replace(hour=2, minute=0)
    app.background.active = True

    assert not app.auto_train_tick(night)  # off until switched on
    assert client.json("POST", "/api/settings", {"auto_train": True})[0] == 200
    assert app.config.auto_train
    assert not app.auto_train_tick(night.replace(hour=13))  # daytime: waits for the night
    assert app.auto_train_tick(night)
    for _ in range(50):
        if not app._model_job:
            break
        time.sleep(0.05)
    assert len(trained) == 1 and not trained[0].test
    state = client.json("GET", "/api/model")[1]
    assert state["auto"]["on"] and state["auto"]["last"]["ok"]
    assert "by itself" in state["auto"]["last"]["result"]
    assert "Up to date" in state["auto"]["waiting"]  # trained on all 24: needs 20 new ones now
    assert auto_train.load(app.config)["examples"] == 24
    assert not app.auto_train_tick(night)
    # Another copy of Skein runs the background work: that one trains, not this one.
    app.background.active = False
    lessons.examples = [{}] * 60
    assert not app.auto_train_tick(night + dt.timedelta(days=1))
