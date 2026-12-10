"""Skein Cloud: keys, plans, daily allowances, and passing chats through to Ollama."""

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from skein import host as H

ORG = "org-1"
FREE, PRO = "ben-free", "ben-pro"


def settings(ollama_url):
    s = json.loads(json.dumps(H.DEFAULTS))
    s["ollama"] = ollama_url
    s["polar"]["organization_id"] = ORG
    s["plans"] = [{"name": "Free", "benefit_id": FREE, "daily_tokens": 100},
                  {"name": "Pro", "benefit_id": PRO, "daily_tokens": 10_000}]
    return s


class FakeOllama(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.seen.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for part in ("Hel", "lo"):
            self.wfile.write(json.dumps({"message": {"role": "assistant", "content": part}, "done": False}).encode() + b"\n")
        self.wfile.write(json.dumps({"message": {"role": "assistant", "content": ""}, "done": True,
                                     "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 20}).encode() + b"\n")


@pytest.fixture
def cloud(tmp_path):
    ollama = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    FakeOllama.seen = []
    checks = []
    keys = {"free-key": FREE, "pro-key": PRO, "other-shop": FREE}

    def check(s, key):
        checks.append(key)
        if key == "polar-down":
            raise OSError("down")
        if key not in keys:
            return None
        org = "someone-else" if key == "other-shop" else ORG
        return {"status": "granted", "organization_id": org, "benefit_id": keys[key]}

    clock = [1_765_000_000.0]
    hst = H.Host(settings(f"http://127.0.0.1:{ollama.server_address[1]}"), H.Ledger(tmp_path / "host.db"),
                 check=check, clock=lambda: clock[0])
    server = ThreadingHTTPServer(("127.0.0.1", 0), H.make_handler(hst))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield {"base": base, "host": hst, "checks": checks, "clock": clock}
    server.shutdown()
    ollama.shutdown()


def call(base, path, key=None, body=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers, method="POST" if body is not None else "GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


CHAT = {"messages": [{"role": "user", "content": "hi"}], "tools": [], "model": "something-else",
        "options": {"num_ctx": 999999}}


def test_chat_streams_through_and_counts_tokens(cloud):
    status, text = call(cloud["base"], "/v1/chat", "pro-key", CHAT)
    assert status == 200
    lines = [json.loads(x) for x in text.splitlines()]
    assert "".join(c["message"]["content"] for c in lines) == "Hello"
    path, sent = FakeOllama.seen[-1]
    # Our model and limits, whatever the request asked for.
    assert path == "/api/chat" and sent["model"] == "loom" and sent["options"]["num_ctx"] == 16384
    assert sent["options"]["num_predict"] == 4096 and sent["stream"] is True
    status, text = call(cloud["base"], "/v1/usage", "pro-key")
    usage = json.loads(text)
    assert usage["plan"] == "Pro" and usage["used"] == 70 and usage["allowance"] == 10_000
    assert usage["resets_at"].endswith("T00:00:00Z") and usage["context"] == 16384


def test_free_plan_stops_at_its_daily_allowance_and_resets(cloud):
    assert call(cloud["base"], "/v1/chat", "free-key", CHAT)[0] == 200   # 70 of 100
    assert call(cloud["base"], "/v1/chat", "free-key", CHAT)[0] == 200   # 140: one chat may go over
    status, text = call(cloud["base"], "/v1/chat", "free-key", CHAT)
    assert status == 429 and "today's Free allowance of 100 tokens" in json.loads(text)["error"]
    assert "Skein Pro" in json.loads(text)["error"]
    cloud["clock"][0] += 86400  # the next day
    assert call(cloud["base"], "/v1/chat", "free-key", CHAT)[0] == 200


def test_bad_keys_are_turned_away_and_remembered(cloud):
    assert call(cloud["base"], "/v1/chat", None, CHAT)[0] == 401
    assert call(cloud["base"], "/v1/usage", "nope")[0] == 403
    assert call(cloud["base"], "/v1/usage", "nope")[0] == 403
    assert cloud["checks"].count("nope") == 1  # asked Polar once, then remembered
    # A key from another Polar shop doesn't work here.
    assert call(cloud["base"], "/v1/usage", "other-shop")[0] == 403
    assert not FakeOllama.seen


def test_valid_keys_are_rechecked_hourly_and_survive_polar_being_down(cloud):
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 200
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 200
    assert cloud["checks"].count("pro-key") == 1
    cloud["clock"][0] += H.GOOD_FOR + 1
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 200
    assert cloud["checks"].count("pro-key") == 2
    # Polar unreachable: a key that was good recently keeps working; an unknown one can't be checked.
    hst = cloud["host"]
    hst.check = lambda s, k: (_ for _ in ()).throw(OSError("down"))
    cloud["clock"][0] += H.GOOD_FOR + 1
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 200
    assert call(cloud["base"], "/v1/usage", "brand-new")[0] == 503


def test_only_chat_goes_in(cloud):
    assert call(cloud["base"], "/api/pull", "pro-key", {"model": "x"})[0] == 404
    assert call(cloud["base"], "/v1/chat", "pro-key", {"messages": []})[0] == 400
    bad = {"messages": [{"role": "root", "content": "x"}]}
    assert call(cloud["base"], "/v1/chat", "pro-key", bad)[0] == 400
    assert call(cloud["base"], "/v1/chat", "pro-key", {"messages": [{"role": "user", "content": 5}]})[0] == 400
    assert not FakeOllama.seen


def test_too_many_wrong_keys_from_one_place_must_wait(cloud):
    for i in range(H.FAILS_PER_10_MIN):
        assert call(cloud["base"], "/v1/usage", f"guess-{i}")[0] == 403
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 429
    cloud["clock"][0] += 601
    assert call(cloud["base"], "/v1/usage", "pro-key")[0] == 200


def test_settings_say_what_is_missing(tmp_path):
    s = json.loads(json.dumps(H.DEFAULTS))
    found = H.problems(s)
    assert any("organization_id" in p for p in found) and any("benefit_id" in p for p in found)
    assert H.problems(settings("http://x")) == []


# -- Claude ---------------------------------------------------------------------

class FakeAnthropic(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAnthropic.seen.append((self.path, dict(self.headers), body))
        if self.path.endswith("count_tokens"):
            return self._send("application/json", json.dumps({"input_tokens": 12}).encode())
        if not body.get("stream"):
            msg = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                   "content": [{"type": "text", "text": "Hi"}], "stop_reason": "end_turn", "stop_sequence": None,
                   "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}
            return self._send("application/json", json.dumps(msg).encode())
        events = [
            ("message_start", {"type": "message_start", "message": {
                "id": "msg_2", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": 500_000, "output_tokens": 1, "cache_read_input_tokens": 0,
                          "cache_creation_input_tokens": 0}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": "Streamed"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                               "usage": {"output_tokens": 100_000, "server_tool_use": {"web_search_requests": 3}}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        out = b"".join(f"event: {e}\ndata: {json.dumps(d)}\n\n".encode() for e, d in events)
        self._send("text/event-stream", out)

    def _send(self, kind, data):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def with_claude(cloud, monkeypatch):
    api = ThreadingHTTPServer(("127.0.0.1", 0), FakeAnthropic)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    FakeAnthropic.seen = []
    monkeypatch.setenv("SKEIN_CLOUD_ANTHROPIC_KEY", "sk-real-secret")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    s = cloud["host"].settings
    s["anthropic_api"] = f"http://127.0.0.1:{api.server_address[1]}"
    s["plans"][1]["claude_dollars"] = 5  # Pro
    yield cloud
    api.shutdown()


def test_claude_goes_through_with_the_real_library_and_is_metered(with_claude):
    import anthropic

    client = anthropic.Anthropic(base_url=with_claude["base"] + "/anthropic", api_key="pro-key", max_retries=0)
    tools = [{"name": "read_file", "description": "Read a file", "input_schema": {"type": "object"}},
             {"type": "web_search_20260318", "name": "web_search"}]
    with client.messages.stream(model="claude-sonnet-5-5", max_tokens=100, tools=tools,
                                messages=[{"role": "user", "content": "hi"}]) as stream:
        final = stream.get_final_message()
    assert final.content[0].text == "Streamed"
    path, headers, body = FakeAnthropic.seen[-1]
    # Our Anthropic key went on to Anthropic; the person's Skein key didn't.
    lower = {k.lower(): v for k, v in headers.items()}
    assert path == "/v1/messages" and lower["x-api-key"] == "sk-real-secret"
    assert "pro-key" not in json.dumps(headers)
    # Sonnet: 0.5M in at $2 + 0.1M out at $10 + 3 searches at 1 cent = $2.03.
    usage = json.loads(call(with_claude["base"], "/v1/usage", "pro-key")[1])["claude"]
    assert usage["spent"] == pytest.approx(2.03) and usage["allowance"] == 5
    assert usage["resets_at"].endswith("-01T00:00:00Z")
    # Not streamed: 1M in at $2 = $2 more. Counting tokens is free.
    client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    client.messages.count_tokens(model="claude-sonnet-5-5", messages=[{"role": "user", "content": "hi"}])
    assert json.loads(call(with_claude["base"], "/v1/usage", "pro-key")[1])["claude"]["spent"] == pytest.approx(4.03)
    # One more takes it over $5; then the plan's Claude is used up for the month.
    client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(anthropic.PermissionDeniedError) as e:
        client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    assert e.value.body["error"]["type"] == "skein_cloud"
    assert "this month's $5.00 of Claude" in e.value.body["error"]["message"]
    with_claude["clock"][0] += 32 * 86400  # next month
    client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])


def test_claude_needs_a_plan_that_includes_it(with_claude):
    import anthropic

    client = anthropic.Anthropic(base_url=with_claude["base"] + "/anthropic", api_key="free-key", max_retries=0)
    with pytest.raises(anthropic.PermissionDeniedError) as e:
        client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    assert "doesn't include Claude" in e.value.body["error"]["message"]
    bad = anthropic.Anthropic(base_url=with_claude["base"] + "/anthropic", api_key="nope", max_retries=0)
    with pytest.raises(anthropic.PermissionDeniedError):
        bad.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    pro = anthropic.Anthropic(base_url=with_claude["base"] + "/anthropic", api_key="pro-key", max_retries=0)
    with pytest.raises(anthropic.BadRequestError):  # a model we can't price
        pro.messages.create(model="gpt-9", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(anthropic.BadRequestError):  # built-in tools billed some other way
        pro.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}],
                            tools=[{"type": "code_execution_20250825", "name": "code_execution"}])
    assert not FakeAnthropic.seen


def test_plans_with_claude_need_an_anthropic_key(monkeypatch):
    for v in H.KEY_VARS:
        monkeypatch.delenv(v, raising=False)
    s = settings("http://x")
    s["plans"][1]["claude_dollars"] = 25
    assert any("Anthropic API key" in p for p in H.problems(s))
    monkeypatch.setenv("SKEIN_CLOUD_ANTHROPIC_KEY", "sk-x")
    assert H.problems(s) == []
