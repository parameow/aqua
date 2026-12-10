"""Telegram, Discord, the gateway between them and Skein, and scheduled tasks."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from skein.background import Background
from skein.gateway import Gateway, GatewayStore, Incoming
from skein.gateway.core import Adapter
from skein.gateway.discord_bot import DiscordAdapter
from skein.gateway.format import split_message, telegram_html
from skein.gateway.telegram import TelegramAdapter
from skein.gateway.websocket import GUID, WebSocket
from skein.prompt import build_system_prompt
from skein.schedule import ScheduleStore, Scheduler, describe, next_run, parse_when
from skein.session import Session
from skein.tools import ToolContext
from skein.tools.recall import recall_tool, search_sessions
from skein.tools.scheduling import schedule_tool

from .test_ollama import FakeOllama, chunk, final


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    # The fake services listen on this computer; don't send them through a proxy.
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")


def wait(pred, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


# -- formatting ---------------------------------------------------------------------


def test_split_message_keeps_code_blocks_whole():
    text = "Intro\n\n" + "\n".join(f"line {i} " + "x" * 30 for i in range(40)) + "\n\n```py\n" + \
        "\n".join(f"print({i})" for i in range(60)) + "\n```\n\nThe end."
    parts = split_message(text, 400)
    assert len(parts) > 3 and all(len(p) <= 400 for p in parts)
    assert all(p.count("```") % 2 == 0 for p in parts)  # a block cut in two is closed and reopened
    assert "".join(parts).count("print(59)") == 1 and parts[-1].endswith("The end.")
    assert all(len(p) <= 300 for p in split_message("a" * 1000, 300))
    assert split_message("   ", 100) == []


def test_telegram_html():
    out = telegram_html("# Title\n**bold** *it* `x<y` [site](https://e.com)\n- item\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
                        "```js\nif (a<b) {}\n```\nsnake_case and 2*3*4")
    assert "<b>Title</b>" in out and "<b>bold</b>" in out and "<i>it</i>" in out
    assert "<code>x&lt;y</code>" in out and '<a href="https://e.com">site</a>' in out
    assert "• item" in out and "<pre>| a | b |\n| 1 | 2 |</pre>" in out
    assert '<pre><code class="language-js">if (a&lt;b) {}</code></pre>' in out
    assert "snake_case and 2*3*4" in out  # not mistaken for italics
    assert telegram_html("<script>") == "&lt;script&gt;"


# -- the gateway, with a fake service ---------------------------------------------------


class FakeAdapter(Adapter):
    platform = "telegram"

    def __init__(self, gateway, token):
        super().__init__(gateway, token)
        self.sent: list[tuple[str, str]] = []
        self.asked: list[tuple[str, str, list]] = []

    def run(self):
        self.gateway.set_status(self.platform, "connected", bot="@fake_bot")
        self.stopped.wait()

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))

    def ask(self, chat_id, text, buttons):
        self.asked.append((chat_id, text, buttons))

    def texts(self):
        return [t for _, t in self.sent]


@pytest.fixture
def gw(config, workdir):
    """A gateway with a fake Telegram, talking to a fake local model."""
    fake = FakeOllama([])
    config.provider = "ollama"
    config.ollama_host = fake.url
    config.ui_cwd = str(workdir)
    events = []
    bg = Background(config, emit=lambda t, **d: events.append((t, d)), adapter_classes={"telegram": FakeAdapter})
    bg.gateway.store.set_token("telegram", "123456:" + "a" * 35)
    assert bg.start()
    wait(lambda: bg.gateway.status.get("telegram", {}).get("state") == "connected")
    try:
        yield bg, bg.gateway.adapters["telegram"], fake, events
    finally:
        bg.stop()
        fake.close()


def msg(text, user="42", chat="42", name="Sam", images=None):
    return Incoming("telegram", chat, user, name, text, images or [])


def let_in(bg, adapter, user="42"):
    bg.gateway.handle(msg("hi", user=user, chat=user))
    code = bg.gateway.store.public()["pending"][-1]["code"]
    assert bg.gateway.store.approve(code)
    adapter.sent.clear()


def test_strangers_get_a_code_and_nothing_else(gw):
    bg, adapter, fake, events = gw
    bg.gateway.handle(msg("delete everything"))
    assert len(adapter.sent) == 1 and "allow code" in adapter.sent[0][1]
    pending = bg.gateway.store.public()["pending"]
    assert pending[0]["name"] == "Sam" and len(pending[0]["code"]) == 6
    assert ("gateway_request", {"platform": "telegram", "name": "Sam", "code": pending[0]["code"]}) in events
    bg.gateway.handle(msg("hello?"))  # asking again gives the same code, not a new request
    assert len(bg.gateway.store.public()["pending"]) == 1
    assert pending[0]["code"].replace("", "") in adapter.sent[1][1].replace(" ", "")
    assert fake.requests == []  # the model never saw it
    # Once allowed, they're in, and this chat is where scheduled results go by default.
    assert bg.gateway.store.approve(pending[0]["code"])["user_id"] == "42"
    assert bg.gateway.store.allowed("telegram", "42")
    assert bg.gateway.store.home("telegram") == "42"
    # The token never reaches the page.
    assert "token" not in json.dumps(bg.gateway.public())


def test_a_message_gets_a_reply_and_a_saved_chat(gw):
    bg, adapter, fake, events = gw
    let_in(bg, adapter)
    fake.replies[:] = [[chunk("Hello Sam! "), chunk("How can I help?"), final()]]
    bg.gateway.handle(msg("hi there"))
    wait(lambda: adapter.texts() == ["Hello Sam! How can I help?"])
    sid = bg.gateway.store.session_for("telegram:42")
    session = Session.load(bg.config, sid)
    assert session.source == "telegram" and session.title == "hi there"
    # It was told it's being messaged from a phone.
    assert "Telegram or Discord" in session.system
    # The next message continues the same chat; /new starts another.
    fake.replies[:] = [[chunk("Still here."), final()]]
    bg.gateway.handle(msg("you there?"))
    wait(lambda: "Still here." in adapter.texts())
    assert len(fake.requests[-1]["messages"]) >= 4
    assert bg.gateway.store.session_for("telegram:42") == sid
    bg.gateway.handle(msg("/new"))
    assert adapter.texts()[-1] == "Started a new chat."
    assert bg.gateway.store.session_for("telegram:42") == ""


def test_approvals_use_buttons_or_yes(gw, workdir):
    bg, adapter, fake, _ = gw
    let_in(bg, adapter)
    write = lambda name: [chunk("Writing it."), chunk(tool_calls=[{"function": {"name": "write_file",
              "arguments": {"path": name, "content": "hi\n"}}}]), final()]
    fake.replies[:] = [write("a.txt"), [chunk("Done."), final()]]
    bg.gateway.handle(msg("make a.txt"))
    wait(lambda: adapter.asked)
    chat, question, buttons = adapter.asked[0]
    assert chat == "42" and "a.txt" in question and [b[0] for b in buttons] == ["Allow", "Deny"]
    assert adapter.texts() == ["Writing it."]  # what it said before the step went out first
    # Someone else pressing the button does nothing.
    assert bg.gateway.button("telegram", "42", "999", buttons[0][1]) == ""
    assert bg.gateway.button("telegram", "42", "42", buttons[0][1]) == "✅ Allowed"
    wait(lambda: "Done." in adapter.texts())
    assert (workdir / "a.txt").read_text() == "hi\n"
    assert bg.gateway.button("telegram", "42", "42", buttons[0][1]) == "This request has expired."
    # Typing "no" answers too.
    fake.replies[:] = [write("b.txt"), [chunk("Okay, I won't."), final()]]
    bg.gateway.handle(msg("make b.txt"))
    wait(lambda: len(adapter.asked) == 2)
    bg.gateway.handle(msg("No"))
    wait(lambda: "Okay, I won't." in adapter.texts())
    assert not (workdir / "b.txt").exists()


def test_commands(gw):
    bg, adapter, fake, events = gw
    let_in(bg, adapter)
    bg.config.quick_commands = {"standup": "Summarise what I did yesterday"}
    bg.gateway.handle(msg("/help@fake_bot"))
    assert "/new" in adapter.texts()[-1] and "/standup" in adapter.texts()[-1]
    bg.gateway.handle(msg("/status"))
    assert "Model: qwen3:8b" in adapter.texts()[-1] and "Idle." in adapter.texts()[-1]
    bg.gateway.handle(msg("/stop"))
    assert "not doing anything" in adapter.texts()[-1]
    bg.gateway.handle(msg("/personality teacher"))
    assert bg.config.personality == "teacher" and "teacher" in adapter.texts()[-1]
    bg.gateway.handle(msg("/personality pirate"))
    assert "Choose one" in adapter.texts()[-1]
    fake.replies[:] = [[chunk("Yesterday you…"), final()]]
    bg.gateway.handle(msg("/standup and keep it short"))
    wait(lambda: "Yesterday you…" in adapter.texts())
    assert fake.requests[-1]["messages"][-1]["content"] == "Summarise what I did yesterday\n\nand keep it short"
    assert "# Personality" in fake.requests[-1]["messages"][0]["content"]


def test_messages_wait_their_turn_and_stop_works(gw):
    bg, adapter, fake, _ = gw
    let_in(bg, adapter)
    slow = [chunk(tool_calls=[{"function": {"name": "run_shell", "arguments": {"command": "sleep 5"}}}]), final()]
    bg.config.approvals = "auto"
    fake.replies[:] = [slow, [chunk("never"), final()]]
    bg.gateway.handle(msg("take your time"))
    runner = bg.gateway.runners["telegram:42"]
    wait(lambda: runner.busy and len(fake.requests) == 1)
    bg.gateway.handle(msg("and then this"))
    assert "when I finish" in adapter.texts()[-1]
    bg.gateway.handle(msg("/stop"))
    wait(lambda: "Stopped." in adapter.texts(), timeout=15)
    wait(lambda: not runner.busy)
    assert "never" not in adapter.texts()  # the queued message was dropped too


# -- Telegram, against a fake Bot API ---------------------------------------------------


class FakeTelegram:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.fail_html = False
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                method = self.path.rsplit("/", 1)[1]
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.calls.append((method, body))
                if "/botBAD" in self.path:
                    return self._reply(401, {"ok": False, "description": "Unauthorized"})
                if method == "getMe":
                    return self._reply(200, {"ok": True, "result": {"id": 777, "username": "skein_test_bot", "first_name": "Skein"}})
                if method == "getUpdates":
                    ups, outer.updates = outer.updates, []
                    if not ups:
                        time.sleep(0.2)
                    return self._reply(200, {"ok": True, "result": ups})
                if method == "sendMessage" and outer.fail_html and body.get("parse_mode"):
                    return self._reply(400, {"ok": False, "description": "can't parse entities"})
                return self._reply(200, {"ok": True, "result": {"message_id": 1}})

            def _reply(self, status, data):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sent(self):
        return [b for m, b in self.calls if m == "sendMessage"]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def telegram(config, monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setattr(TelegramAdapter, "api", fake.url)
    handled = []
    gateway = Gateway(config)
    gateway.handle = handled.append
    gateway.button = lambda *a: "✅ Allowed"
    yield fake, gateway, handled
    gateway.stop()
    fake.close()


def test_telegram_receives_and_sends(telegram):
    fake, gateway, handled = telegram
    adapter = TelegramAdapter(gateway, "123:" + "t" * 35)
    gateway.adapters["telegram"] = adapter
    adapter.start()
    wait(lambda: gateway.status.get("telegram", {}).get("state") == "connected")
    assert gateway.status["telegram"]["bot"] == "@skein_test_bot"
    assert any(m == "setMyCommands" for m, _ in fake.calls)
    fake.updates = [
        {"update_id": 1, "message": {"chat": {"id": 5, "type": "private"}, "from": {"id": 9, "first_name": "Sam"}, "text": "hello"}},
        # In a group, only messages that mention the bot count.
        {"update_id": 2, "message": {"chat": {"id": -1, "type": "group"}, "from": {"id": 9}, "text": "chatting among ourselves"}},
        {"update_id": 3, "message": {"chat": {"id": -1, "type": "group"}, "from": {"id": 9, "first_name": "Sam"}, "text": "@skein_test_bot what's up"}},
        {"update_id": 4, "message": {"chat": {"id": 5, "type": "private"}, "from": {"id": 1, "is_bot": True}, "text": "beep"}},
        {"update_id": 5, "callback_query": {"id": "cb", "from": {"id": 9}, "data": "a:00000000:allow",
                                            "message": {"message_id": 3, "chat": {"id": 5}, "text": "Allow it?"}}},
    ]
    wait(lambda: len(handled) == 2 and any(m == "editMessageText" for m, _ in fake.calls))
    assert [(h.chat_id, h.user_id, h.user_name, h.text) for h in handled] == [
        ("5", "9", "Sam", "hello"), ("-1", "9", "Sam", "what's up")]
    edit = next(b for m, b in fake.calls if m == "editMessageText")
    assert edit["text"].endswith("✅ Allowed")
    # The next poll asks for updates after the last one it saw.
    wait(lambda: any(m == "getUpdates" and b.get("offset") == 6 for m, b in fake.calls))

    adapter.send("5", "**Done**\n\n```\ncode\n```")
    sent = fake.sent()[-1]
    assert sent["parse_mode"] == "HTML" and "<b>Done</b>" in sent["text"] and "<pre><code>code</code></pre>" in sent["text"]
    adapter.ask("5", "Allow it?", [("Allow", "a:1:allow"), ("Deny", "a:1:deny")])
    assert fake.sent()[-1]["reply_markup"]["inline_keyboard"][0][1] == {"text": "Deny", "callback_data": "a:1:deny"}
    fake.fail_html = True  # formatting Telegram can't read: sent as plain text instead
    adapter.send("5", "odd *text")
    assert fake.sent()[-1] == {"chat_id": "5", "text": "odd *text", "disable_web_page_preview": True}
    adapter.stop()


def test_telegram_reports_a_bad_token(telegram):
    fake, gateway, _ = telegram
    adapter = TelegramAdapter(gateway, "BAD")
    adapter.run()
    assert gateway.status["telegram"]["state"] == "error"
    assert "BotFather" in gateway.status["telegram"]["error"]


# -- certificates -----------------------------------------------------------------------


@pytest.fixture
def https_telegram(tmp_path, monkeypatch):
    """FakeTelegram behind HTTPS with a certificate nobody trusts yet."""
    import shutil
    import ssl
    import subprocess

    from skein.gateway import net

    if not shutil.which("openssl"):
        pytest.skip("needs openssl to make a test certificate")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    fake = FakeTelegram()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    fake.server.socket = ctx.wrap_socket(fake.server.socket, server_side=True)
    monkeypatch.setattr(TelegramAdapter, "api", fake.url.replace("http:", "https:"))
    monkeypatch.setattr(net, "_context", None)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    yield fake, cert
    fake.close()
    net._context = None


def test_an_untrusted_certificate_is_explained(https_telegram, config):
    _fake, _cert = https_telegram
    gateway = Gateway(config)
    adapter = TelegramAdapter(gateway, "123:abc")
    t = threading.Thread(target=adapter.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not gateway.status.get("telegram", {}).get("error"):
        time.sleep(0.05)
    adapter.stop()
    t.join(5)
    status = gateway.status["telegram"]
    assert status["state"] == "connecting"
    assert "security certificate" in status["error"] and "VPN" in status["error"]


def test_certificates_the_computer_trusts_are_trusted(https_telegram, config, monkeypatch):
    # Trusting the certificate system-wide (here through SSL_CERT_FILE) is enough for the bot.
    _fake, cert = https_telegram
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    gateway = Gateway(config)
    adapter = TelegramAdapter(gateway, "123:abc")
    assert adapter.call("getMe")["username"] == "skein_test_bot"
    from skein.gateway import net
    pytest.importorskip("truststore")
    assert type(net.ssl_context()).__module__.startswith("truststore")  # the system checks, like a browser


# -- Discord, against a fake gateway and REST API ------------------------------------------


class FakeDiscord:
    """Discord's REST API on one port and its WebSocket gateway on another."""

    def __init__(self, intents_ok=True):
        self.rest: list[tuple[str, str, dict]] = []
        self.received: list[dict] = []
        self.to_send: list[dict] = []
        self.intents_ok = intents_ok
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else {}
                outer.rest.append((method, self.path, body))
                if self.headers.get("Authorization") != "Bot " + "d" * 60:
                    data, status = {"message": "401: Unauthorized"}, 401
                elif self.path == "/users/@me":
                    data, status = {"id": "100", "username": "skeinbot"}, 200
                else:
                    data, status = {"id": "1"}, 200
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.api = f"http://127.0.0.1:{self.http.server_port}"
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.ws_url = f"ws://127.0.0.1:{self.sock.getsockname()[1]}/?v=10&encoding=json"
        threading.Thread(target=self._serve, daemon=True).start()

    @staticmethod
    def _frame(text):
        data = text.encode()
        n = len(data)
        head = struct.pack("!BB", 0x81, n) if n < 126 else struct.pack("!BBH", 0x81, 126, n)
        return head + data

    @staticmethod
    def _read_frame(conn):
        def read(n):
            buf = b""
            while len(buf) < n:
                part = conn.recv(n - len(buf))
                if not part:
                    raise ConnectionError
                buf += part
            return buf
        b1, b2 = read(2)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", read(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", read(8))[0]
        mask = read(4)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(read(n)))
        return b1 & 0x0F, payload

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                head += conn.recv(1024)
            key = next(ln.split(":", 1)[1].strip() for ln in head.decode().split("\r\n") if ln.lower().startswith("sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode())
            conn.sendall(self._frame(json.dumps({"op": 10, "d": {"heartbeat_interval": 500}})))
            conn.sendall(b"\x89\x00")  # a ping, which the client must answer
            while True:
                op, payload = self._read_frame(conn)
                if op == 0x8:
                    return
                if op != 0x1:
                    continue
                p = json.loads(payload)
                self.received.append(p)
                if p["op"] == 1:
                    conn.sendall(self._frame(json.dumps({"op": 11})))
                elif p["op"] == 2:
                    if not self.intents_ok:
                        conn.sendall(struct.pack("!BB", 0x88, 2) + struct.pack("!H", 4014))
                        return
                    conn.sendall(self._frame(json.dumps({"op": 0, "s": 1, "t": "READY", "d": {
                        "session_id": "s1", "resume_gateway_url": self.ws_url.split("/?")[0]}})))
                    for i, event in enumerate(self.to_send):
                        conn.sendall(self._frame(json.dumps({"op": 0, "s": i + 2, **event})))
        except (OSError, ConnectionError, StopIteration):
            pass
        finally:
            conn.close()

    def close(self):
        self.sock.close()
        self.http.shutdown()
        self.http.server_close()


def test_websocket_client_round_trip():
    fake = FakeDiscord()
    try:
        ws = WebSocket(fake.ws_url)
        assert json.loads(ws.recv())["op"] == 10  # the ping in between was answered silently
        ws.send(json.dumps({"op": 1, "d": None}))
        assert json.loads(ws.recv()) == {"op": 11}
        ws.close()
    finally:
        fake.close()


def test_discord_receives_and_sends(config, monkeypatch):
    fake = FakeDiscord()
    fake.to_send = [
        {"t": "MESSAGE_CREATE", "d": {"channel_id": "c1", "author": {"id": "9", "global_name": "Sam"}, "content": "hello"}},
        # In a server, only messages that mention the bot count.
        {"t": "MESSAGE_CREATE", "d": {"guild_id": "g", "channel_id": "c2", "author": {"id": "9"}, "content": "just chatting", "mentions": []}},
        {"t": "MESSAGE_CREATE", "d": {"guild_id": "g", "channel_id": "c2", "author": {"id": "9", "username": "sam"},
                                      "content": "<@100> what's up", "mentions": [{"id": "100"}]}},
        {"t": "MESSAGE_CREATE", "d": {"channel_id": "c1", "author": {"id": "100"}, "content": "my own message"}},
        {"t": "INTERACTION_CREATE", "d": {"type": 3, "id": "i1", "token": "tok", "channel_id": "c1", "user": {"id": "9"},
                                          "data": {"custom_id": "a:00000000:allow"}, "message": {"content": "Allow it?"}}},
    ]
    monkeypatch.setattr(DiscordAdapter, "api", fake.api)
    monkeypatch.setattr(DiscordAdapter, "gateway_url", fake.ws_url)
    gateway = Gateway(config)
    handled = []
    gateway.handle = handled.append
    gateway.button = lambda *a: "✅ Allowed"
    adapter = DiscordAdapter(gateway, "d" * 60)
    gateway.adapters["discord"] = adapter
    adapter.start()
    try:
        wait(lambda: gateway.status.get("discord", {}).get("state") == "connected")
        identify = next(p for p in fake.received if p["op"] == 2)
        assert identify["d"]["intents"] & (1 << 15)  # message content
        wait(lambda: len(handled) == 2 and any("/callback" in path for _, path, _ in fake.rest))
        assert [(h.chat_id, h.user_name, h.text) for h in handled] == [("c1", "Sam", "hello"), ("c2", "sam", "what's up")]
        callback = next(b for _, path, b in fake.rest if path == "/interactions/i1/tok/callback")
        assert callback == {"type": 7, "data": {"content": "Allow it?\n\n✅ Allowed", "components": []}}
        wait(lambda: any(p["op"] == 1 for p in fake.received), timeout=5)  # heartbeats

        adapter.send("c1", "x" * 2500)
        posts = [b for m, path, b in fake.rest if path == "/channels/c1/messages"]
        assert len(posts) == 2 and all(len(b["content"]) <= 2000 for b in posts)
        assert posts[0]["allowed_mentions"] == {"parse": []}
        adapter.ask("c1", "Allow it?", [("Allow", "a:1:allow"), ("Deny", "a:1:deny")])
        buttons = [b for m, path, b in fake.rest if path == "/channels/c1/messages"][-1]["components"][0]["components"]
        assert [(b["label"], b["style"], b["custom_id"]) for b in buttons] == [("Allow", 3, "a:1:allow"), ("Deny", 4, "a:1:deny")]
    finally:
        adapter.stop()
        fake.close()


def test_discord_explains_missing_intent_and_bad_token(config, monkeypatch):
    fake = FakeDiscord(intents_ok=False)
    monkeypatch.setattr(DiscordAdapter, "api", fake.api)
    monkeypatch.setattr(DiscordAdapter, "gateway_url", fake.ws_url)
    try:
        gateway = Gateway(config)
        DiscordAdapter(gateway, "d" * 60).run()
        assert gateway.status["discord"]["state"] == "error"
        assert "Message Content Intent" in gateway.status["discord"]["error"]
        DiscordAdapter(gateway, "e" * 60).run()
        assert "token" in gateway.status["discord"]["error"]
    finally:
        fake.close()


# -- scheduled tasks ------------------------------------------------------------------


def test_parse_when():
    now = dt.datetime(2026, 12, 10, 13, 0)  # a Thursday
    cases = {
        "every 30 minutes": ("every 30 minutes", dt.datetime(2026, 12, 10, 13, 30)),
        "every day at 8am": ("every day at 8am", dt.datetime(2026, 12, 11, 8, 0)),
        "daily 18:30": ("every day at 6:30pm", dt.datetime(2026, 12, 10, 18, 30)),
        "weekdays at 9:00": ("weekdays at 9am", dt.datetime(2026, 12, 11, 9, 0)),
        "every monday at 9am": ("Mondays at 9am", dt.datetime(2026, 12, 14, 9, 0)),
        "mon,wed,fri at 7pm": ("Mondays, Wednesdays, Fridays at 7pm", dt.datetime(2026, 12, 11, 19, 0)),
        "8am every day": ("every day at 8am", dt.datetime(2026, 12, 11, 8, 0)),
        "in 20 minutes": ("once, Thu 10 Dec at 1:20pm", dt.datetime(2026, 12, 10, 13, 20)),
        "at 9am": ("once, Fri 11 Dec at 9am", dt.datetime(2026, 12, 11, 9, 0)),
        "2026-12-24 at 09:00": ("once, Thu 24 Dec at 9am", dt.datetime(2026, 12, 24, 9, 0)),
    }
    for text, (said, first) in cases.items():
        spec = parse_when(text, now)
        assert describe(spec) == said, text
        assert next_run(spec, now) == first, text
    for bad in ["every 2 minutes", "today at 9am", "whenever", "at 25:00", "every funday at 9"]:
        with pytest.raises(ValueError):
            parse_when(bad, now)


def test_due_tasks_run_once_and_move_on(config):
    store = ScheduleStore(config.home)
    t0 = dt.datetime(2026, 12, 10, 7, 0)
    daily = store.add("News", "Summarise the news", "every day at 8am", now=t0)
    once = store.add("", "Remind me to call Mum", "in 30 minutes", now=t0)
    assert once["name"] == "Remind me to call Mum"
    assert [j["id"] for j in store.claim_due(dt.datetime(2026, 12, 10, 7, 40))] == [once["id"]]
    assert store.claim_due(dt.datetime(2026, 12, 10, 7, 41)) == []  # claimed: not again
    assert store.get(once["id"])["enabled"] is False
    assert [j["id"] for j in store.claim_due(dt.datetime(2026, 12, 10, 8, 0, 5))] == [daily["id"]]
    assert store.get(daily["id"])["next_run"] == "2026-12-11T08:00:00"
    # Missed by a day (Skein was closed): skipped with a note, and moved on.
    assert store.claim_due(dt.datetime(2026, 12, 12, 20, 0)) == []
    assert "Missed" in store.get(daily["id"])["last_status"]
    assert store.get(daily["id"])["next_run"] == "2026-12-13T08:00:00"
    ran = []
    sched = Scheduler(store, ran.append)
    store.update(daily["id"], next_run="2026-12-10T00:00:00")
    assert sched.tick(dt.datetime(2026, 12, 10, 1, 0)) == [daily["id"]]
    wait(lambda: ran and not sched.running)
    assert ran[0]["id"] == daily["id"]


def test_a_scheduled_run_reports_back(gw):
    bg, adapter, fake, events = gw
    let_in(bg, adapter)
    fake.replies[:] = [[chunk("Good morning! It's sunny."), final()]]
    job = bg.schedules.add("Morning", "Tell me the weather", "every day at 8am", deliver="telegram:42")
    assert bg.scheduler.run_now(job["id"])
    wait(lambda: any(t == "scheduled" for t, _ in events))
    assert adapter.texts()[-1] == "⏰ Morning\n\nGood morning! It's sunny."
    done = bg.schedules.get(job["id"])
    assert done["last_status"] == "Done" and done["runs"] == 1
    session = Session.load(bg.config, done["last_session"])
    assert session.source == "schedule" and session.title == "Morning"
    assert "scheduled task" in json.dumps(fake.requests[-1]["messages"][-1])
    # Nobody can approve during a run: such steps are skipped and reported.
    fake.replies[:] = [[chunk(tool_calls=[{"function": {"name": "write_file", "arguments": {"path": "x.txt", "content": "x"}}}]), final()],
                       [chunk("I couldn't write the file."), final()]]
    job2 = bg.schedules.add("Write", "Write x.txt", "every day at 9am", deliver="app")
    events.clear()
    bg.scheduler.run_now(job2["id"])
    wait(lambda: any(t == "scheduled" for t, _ in events))
    data = next(d for t, d in events if t == "scheduled")
    assert "Skipped because it needed your OK" in data["text"] and data["in_app"]


def test_schedule_tool_sends_results_back_where_it_was_asked(config, workdir):
    ctx = ToolContext(config=config, cwd=workdir, origin="telegram:42")
    out = schedule_tool.handler({"action": "create", "name": "Stretch", "task": "Remind the user to stretch",
                                 "when": "every 2 hours"}, ctx)
    assert "every 2 hours" in out and "Telegram" in out
    job = ScheduleStore(config.home).list()[0]
    assert job["deliver"] == "telegram:42"
    assert job["id"] in schedule_tool.handler({"action": "list"}, ctx)
    assert "Paused" in schedule_tool.handler({"action": "pause", "id": job["id"]}, ctx)
    app_ctx = ToolContext(config=config, cwd=workdir, origin="app")
    schedule_tool.handler({"action": "create", "task": "x", "when": "at 9am"}, app_ctx)
    assert ScheduleStore(config.home).list()[1]["deliver"] == "app"
    assert "Deleted" in schedule_tool.handler({"action": "delete", "id": job["id"]}, ctx)


# -- recall, personality, your instructions ------------------------------------------------


def test_recall_finds_earlier_chats(config, workdir):
    for title, words in [("Backup script", "Let's write an rsync backup script for the photos"),
                         ("Holiday", "Plan a trip to Lisbon in May")]:
        s = Session(config)
        s.title = title
        s.messages = [{"role": "user", "content": words},
                      {"role": "assistant", "content": [{"type": "text", "text": "Sure, here's a plan."}]}]
        s.save()
        time.sleep(0.01)
    found = search_sessions(config, "the rsync backup")
    assert found[0]["title"] == "Backup script" and "rsync" in found[0]["snippets"][0]
    assert len(found) == 1
    ctx = ToolContext(config=config, cwd=workdir, session_id=found[0]["id"])
    assert "No earlier chats" in recall_tool.handler({"query": "rsync"}, ctx)  # leaves out this chat
    assert "Lisbon" in recall_tool.handler({"query": "lisbon trip"}, ToolContext(config=config, cwd=workdir))


def test_personality_and_instructions_go_in_the_prompt(config, memory, skills, workdir):
    plain = build_system_prompt(memory, skills, workdir)
    assert "# Personality" not in plain and "instructions for you" not in plain
    styled = build_system_prompt(memory, skills, workdir, personality="concise", soul="Call me Captain.",
                                 recall=True, schedule=True)
    assert "Be brief" in styled and "Call me Captain." in styled
    assert "recall tool" in styled and "schedule tool" in styled
    config.soul_path.write_text("x" * 10000)
    assert len(config.soul()) == 4000


# -- questions, more commands and voice ---------------------------------------------------


def test_questions_use_buttons_or_a_typed_answer(gw):
    bg, adapter, fake, _ = gw
    let_in(bg, adapter)
    ask = lambda choices: [chunk(tool_calls=[{"function": {"name": "ask_user", "arguments":
                                              {"question": "Which colour?", "choices": choices}}}]), final()]
    fake.replies[:] = [ask(["Red", "Blue"]), [chunk("Blue it is."), final()]]
    bg.gateway.handle(msg("paint it"))
    wait(lambda: adapter.asked)
    chat, text, buttons = adapter.asked[0]
    assert "Which colour?" in text and [b[0] for b in buttons] == ["Red", "Blue"]
    assert bg.gateway.button("telegram", "42", "999", buttons[1][1]) == ""  # not theirs to answer
    assert bg.gateway.button("telegram", "42", "42", buttons[1][1]) == "👉 Blue"
    wait(lambda: "Blue it is." in adapter.texts())
    assert "The user answered: Blue" in json.dumps(fake.requests[-1]["messages"])
    assert bg.gateway.button("telegram", "42", "42", buttons[0][1]) == "This question has expired."
    # Typing an answer works too, also for open questions.
    fake.replies[:] = [ask([]), [chunk("Green, then."), final()]]
    bg.gateway.handle(msg("paint it again"))
    wait(lambda: any("Which colour?" in t for t in adapter.texts()[-2:]))
    bg.gateway.handle(msg("green please"))
    wait(lambda: "Green, then." in adapter.texts())
    assert "The user answered: green please" in json.dumps(fake.requests[-1]["messages"])


def test_retry_undo_title_usage_and_sethome(gw):
    bg, adapter, fake, events = gw
    let_in(bg, adapter)
    bg.gateway.handle(msg("/retry"))
    assert "nothing to try again" in adapter.texts()[-1]
    fake.replies[:] = [[chunk("First go."), final()], [chunk("Second go."), final()]]
    bg.gateway.handle(msg("tell me a joke"))
    wait(lambda: "First go." in adapter.texts())
    bg.gateway.handle(msg("/retry"))
    wait(lambda: "Second go." in adapter.texts())
    runner = bg.gateway.runners["telegram:42"]
    wait(lambda: not runner.busy)
    roles = [m["role"] for m in runner.agent.session.messages]
    assert roles == ["user", "assistant"]  # the first answer was replaced
    assert fake.requests[-1]["messages"][-1]["content"] == "tell me a joke"
    bg.gateway.handle(msg("/undo"))
    assert "Forgot your last message" in adapter.texts()[-1] and "tell me a joke" in adapter.texts()[-1]
    assert runner.agent.session.messages == []
    bg.gateway.handle(msg("/title"))
    assert "This chat is called" in adapter.texts()[-1]
    bg.gateway.handle(msg("/title   Jokes   and more"))
    assert adapter.texts()[-1] == "Renamed to “Jokes and more”."
    assert Session.load(bg.config, runner.agent.session.id).title == "Jokes and more"
    bg.gateway.handle(msg("/usage"))
    assert "/new" in adapter.texts()[-1]
    bg.gateway.store.set_home("telegram", "7")
    bg.gateway.handle(msg("/sethome"))
    assert bg.gateway.store.home("telegram") == "42" and "this chat" in adapter.texts()[-1]


def test_voice_messages(gw, tmp_path):
    bg, adapter, fake, _ = gw
    let_in(bg, adapter)
    voice_msg = lambda: Incoming("telegram", "42", "42", "Sam", "", [], voice=lambda: b"audio", voice_suffix=".ogg")
    bg.config.voice_command = ""
    import skein.voice as voice_mod
    if not voice_mod.available(bg.config):
        bg.gateway.handle(voice_msg())
        wait(lambda: adapter.texts() and "voice messages" in adapter.texts()[-1])
    script = tmp_path / "hear.py"
    script.write_text("print('what time is it')")
    bg.config.voice_command = f'"{sys.executable}" "{script}" {{input}}'
    fake.replies[:] = [[chunk("It's noon."), final()]]
    bg.gateway.handle(voice_msg())
    wait(lambda: "It's noon." in adapter.texts())
    assert "🎤 “what time is it”" in adapter.texts()
    assert fake.requests[-1]["messages"][-1]["content"] == "what time is it"
    # Strangers' voice notes are never transcribed.
    adapter.sent.clear()
    bg.gateway.handle(Incoming("telegram", "9", "9", "Eve", "", [], voice=lambda: 1 / 0, voice_suffix=".ogg"))
    assert "allow code" in adapter.texts()[-1]


def test_daily_summary_is_written_without_a_model_and_sent(gw):
    import datetime as dt
    import json as _json

    from skein import billing
    from skein.session import Session

    bg, adapter, fake, events = gw
    config = bg.config
    s = Session(config)
    s.title, s.messages = "Plan the garden", [{"role": "user", "content": "hi"}]
    s.save()
    config.monthly_limit = 10
    billing.record_request(config, session_id=s.id, source="app", model="claude-haiku-5-5",
                           usage={"input": 0, "output": 17_000_000})  # $8.50
    billing.record_helper(config, helper="chatgpt", ok=False, seconds=30)
    failed = bg.schedules.add("Morning news", "news please", "every day at 8am")
    bg.schedules.update(failed["id"], last_run=dt.datetime.now().replace(microsecond=0).isoformat(),
                        last_status="Failed: no internet")
    bg.gateway.handle(msg("hello", user="7", chat="7", name="Robin"))  # a stranger asking in
    adapter.sent.clear()

    job = bg.schedules.add("", "", "every day at 9pm", deliver="telegram:42", kind="summary")
    assert job["name"] == "Daily summary" and job["kind"] == "summary"
    bg.run_job(job)

    assert fake.requests == []  # no model was asked
    [(chat, text)] = [(c, t) for c, t, *_ in adapter.sent]
    assert chat == "42" and text.startswith("⏰ Daily summary")
    assert "“Plan the garden”" in text and "1 ran, 1 failed" in text and "ChatGPT 1 job (1 failed)" in text
    assert "$8.50 since yesterday" in text and "85% of your $10.00 limit" in text
    assert "“Morning news” failed: no internet" in text and "Robin wants to talk to Skein on Telegram" in text
    saved = bg.schedules.get(job["id"])
    assert saved["last_status"] == "Done" and saved["runs"] == 1
    chat_file = _json.loads((config.sessions_dir / f"{saved['last_session']}.json").read_text(encoding="utf-8"))
    assert chat_file["source"] == "schedule" and chat_file["messages"][1]["content"][0]["text"].startswith("**Your day")
    with pytest.raises(ValueError):
        bg.schedules.add("x", "y", "every day at 9pm", kind="weird")
