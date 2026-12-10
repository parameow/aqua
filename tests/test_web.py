from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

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


@pytest.fixture
def web(config, workdir):
    fake = FakeOllama([
        [chunk("Writing it."),
         chunk(tool_calls=[{"function": {"name": "write_file",
                                         "arguments": {"path": "notes.txt", "content": "hello\n"}}}]),
         final()],
        [chunk("Done, notes.txt says hello."), final()],
    ])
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


def test_index_and_static(web):
    client, _, _ = web
    status, headers, body = client.call("GET", "/", token=None)
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    status, headers, _ = client.call("GET", "/app.js", token=None)
    assert status == 200 and headers["Content-Type"].startswith("application/javascript")
    assert client.call("GET", "/../pyproject.toml", token=None)[0] == 404
    assert client.call("GET", "/.hidden", token=None)[0] == 404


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
