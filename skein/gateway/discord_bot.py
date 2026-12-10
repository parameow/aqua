"""Discord: a bot that answers your direct messages, and messages in a server that mention it.

It connects out to Discord's gateway (a WebSocket), so nothing needs opening on your router.
In the Discord Developer Portal, the bot needs "Message Content Intent" switched on."""

from __future__ import annotations

import base64
import json
import random
import re
import threading
import time
import urllib.error
import urllib.request

from .core import Adapter, Incoming
from .format import split_message
from .websocket import WebSocket, WebSocketClosed
from .net import reach_error, urlopen

MAX_VOICE = 20 * 1024 * 1024

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
# Server messages, direct messages, and the text of messages.
INTENTS = (1 << 0) | (1 << 9) | (1 << 12) | (1 << 15)
MAX_IMAGE = 8_000_000
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
FATAL = {
    4004: "Discord didn't accept the bot token. Copy it again from the Developer Portal (Bot → Reset Token).",
    4010: "Discord refused the connection (invalid shard).",
    4011: "Discord refused the connection (sharding required).",
    4012: "Discord refused the connection (invalid API version).",
    4013: "Discord refused the connection (invalid intents).",
    4014: "Switch on \"Message Content Intent\" for your bot in the Discord Developer Portal "
          "(Bot → Privileged Gateway Intents), then click Reconnect.",
}


class DiscordError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Fatal(Exception):
    pass


class DiscordAdapter(Adapter):
    platform = "discord"
    limit = 1900  # Discord allows 2000
    api = API
    gateway_url = GATEWAY

    def __init__(self, gateway, token: str):
        super().__init__(gateway, token)
        self.bot_id = ""
        self.ws: WebSocket | None = None
        self.seq: int | None = None
        self.session_id = ""
        self.resume_url = ""
        self._acked = True

    # -- HTTP -----------------------------------------------------------------------

    def rest(self, method: str, path: str, body: dict | None = None, _wait: float = 20) -> object:
        data = json.dumps(body).encode() if body is not None else None
        for _attempt in range(3):
            req = urllib.request.Request(self.api + path, data=data, method=method, headers={
                "Authorization": f"Bot {self.token}",
                "User-Agent": "DiscordBot (https://github.com/parameow/skein, 0.1)",
                **({"Content-Type": "application/json"} if data is not None else {}),
            })
            try:
                with urlopen(req, timeout=_wait) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                try:
                    info = json.loads(e.read() or b"{}")
                except ValueError:
                    info = {}
                if e.code == 429:
                    time.sleep(min(30, float(info.get("retry_after", 1))))
                    continue
                raise DiscordError(e.code, info.get("message") or f"HTTP {e.code}") from None
        raise DiscordError(429, "rate limited")

    # -- the connection ---------------------------------------------------------------

    def run(self) -> None:
        me = None
        while me is None:
            try:
                me = self.rest("GET", "/users/@me")
            except DiscordError as e:
                msg = FATAL[4004] if e.status == 401 else str(e)
                self.gateway.set_status(self.platform, "error", msg)
                return
            except OSError as e:
                self.gateway.set_status(self.platform, "connecting", reach_error("Discord", e))
                if self.stopped.wait(15):
                    return
        self.bot_id = str(me.get("id", ""))
        self.bot_name = me.get("global_name") or me.get("username") or ""
        failures = 0
        while not self.stopped.is_set():
            started = time.monotonic()
            try:
                self._connection()
            except Fatal as e:
                self.gateway.set_status(self.platform, "error", str(e))
                return
            except (OSError, WebSocketClosed, ValueError) as e:
                if self.stopped.is_set():
                    return
                code = getattr(e, "code", None)
                if code in FATAL:
                    self.gateway.set_status(self.platform, "error", FATAL[code])
                    return
                if code in (4007, 4009):  # the session can't be resumed
                    self.session_id = ""
                failures = 0 if time.monotonic() - started > 60 else failures + 1
                if failures >= 3:
                    self.gateway.set_status(self.platform, "connecting", "Lost the connection to Discord. Retrying…")
            if self.stopped.wait(min(60, 1 + 2 ** failures * random.random())):
                return

    def stop(self) -> None:
        super().stop()
        if self.ws is not None:
            self.ws.close()

    def _send_op(self, op: int, d) -> None:
        if self.ws is not None:
            self.ws.send(json.dumps({"op": op, "d": d}))

    def _connection(self) -> None:
        url = self.resume_url if (self.session_id and self.resume_url) else self.gateway_url
        if "?" not in url:
            url += "/?v=10&encoding=json"
        ws = WebSocket(url)
        self.ws = ws
        try:
            hello = json.loads(ws.recv())
            if hello.get("op") != 10:
                raise WebSocketClosed(None, "no hello from Discord")
            interval = hello["d"]["heartbeat_interval"] / 1000
            ws.settimeout(interval * 2 + 10)
            beat_stop = threading.Event()
            self._acked = True
            threading.Thread(target=self._heartbeat, args=(ws, interval, beat_stop), daemon=True).start()
            if self.session_id:
                self._send_op(6, {"token": self.token, "session_id": self.session_id, "seq": self.seq})
            else:
                self._send_op(2, {"token": self.token, "intents": INTENTS,
                                  "properties": {"os": "skein", "browser": "skein", "device": "skein"}})
            try:
                while not self.stopped.is_set():
                    p = json.loads(ws.recv())
                    if p.get("s") is not None:
                        self.seq = p["s"]
                    op = p.get("op")
                    if op == 0:
                        self._dispatch(p.get("t"), p.get("d") or {})
                    elif op == 1:
                        self._send_op(1, self.seq)
                    elif op == 11:
                        self._acked = True
                    elif op == 7:  # Discord asks us to reconnect (and resume)
                        return
                    elif op == 9:  # invalid session
                        if not p.get("d"):
                            self.session_id = ""
                        self.stopped.wait(1 + 4 * random.random())
                        return
            finally:
                beat_stop.set()
        finally:
            ws.close(4000)
            self.ws = None

    def _heartbeat(self, ws: WebSocket, interval: float, stop: threading.Event) -> None:
        if stop.wait(interval * random.random()):
            return
        while not stop.is_set():
            if not self._acked:  # no answer to the last beat: the connection is dead
                ws.close(4000)
                return
            self._acked = False
            try:
                ws.send(json.dumps({"op": 1, "d": self.seq}))
            except OSError:
                return
            if stop.wait(interval):
                return

    def _dispatch(self, event: str | None, d: dict) -> None:
        if event == "READY":
            self.session_id = d.get("session_id", "")
            self.resume_url = d.get("resume_gateway_url", "")
            self.gateway.set_status(self.platform, "connected", bot=self.bot_name)
        elif event == "RESUMED":
            self.gateway.set_status(self.platform, "connected", bot=self.bot_name)
        elif event == "MESSAGE_CREATE":
            threading.Thread(target=self._message, args=(d,), daemon=True).start()
        elif event == "INTERACTION_CREATE":
            threading.Thread(target=self._interaction, args=(d,), daemon=True).start()

    def _message(self, d: dict) -> None:
        author = d.get("author") or {}
        if author.get("bot") or str(author.get("id")) == self.bot_id:
            return
        text = d.get("content") or ""
        if d.get("guild_id"):
            # In a server, answer only when mentioned or replied to.
            mentioned = any(str(m.get("id")) == self.bot_id for m in d.get("mentions") or [])
            ref = ((d.get("referenced_message") or {}).get("author") or {}).get("id")
            if not mentioned and str(ref) != self.bot_id:
                return
            text = re.sub(rf"<@!?{re.escape(self.bot_id)}>", "", text).strip()
        images = []
        for att in d.get("attachments") or []:
            ctype = str(att.get("content_type") or "").split(";")[0]
            if ctype in IMAGE_TYPES and (att.get("size") or 0) <= MAX_IMAGE and att.get("url"):
                try:
                    with urlopen(att["url"], timeout=60) as r:
                        data = r.read(MAX_IMAGE + 1)
                    if len(data) <= MAX_IMAGE:
                        images.append({"media_type": ctype, "data": base64.b64encode(data).decode()})
                except OSError:
                    pass
        name = author.get("global_name") or author.get("username") or ""
        incoming = Incoming(self.platform, str(d.get("channel_id")), str(author.get("id", "")), name, text, images)
        for att in d.get("attachments") or []:
            ctype = str(att.get("content_type") or "").split(";")[0]
            if ctype.startswith("audio/") and att.get("url") and (att.get("size") or 0) <= MAX_VOICE:
                def fetch(url: str = att["url"]) -> bytes | None:
                    with urlopen(url, timeout=60) as r:
                        data = r.read(MAX_VOICE + 1)
                    return data if len(data) <= MAX_VOICE else None
                incoming.voice = fetch
                incoming.voice_suffix = "." + (ctype.split("/", 1)[1].replace("mpeg", "mp3") or "ogg")
                break
        self.gateway.handle(incoming)

    def _interaction(self, d: dict) -> None:
        if d.get("type") != 3:  # only button presses
            return
        user = (d.get("member") or {}).get("user") or d.get("user") or {}
        msg = d.get("message") or {}
        label = self.gateway.button(self.platform, str(d.get("channel_id", "")), str(user.get("id", "")),
                                    (d.get("data") or {}).get("custom_id", ""))
        if label:
            reply = {"type": 7, "data": {"content": ((msg.get("content") or "") + f"\n\n{label}")[:2000],
                                         "components": []}}
        else:
            reply = {"type": 4, "data": {"content": "Only the people this Skein belongs to can answer that.",
                                         "flags": 64}}
        try:
            self.rest("POST", f"/interactions/{d.get('id')}/{d.get('token')}/callback", reply)
        except (DiscordError, OSError):
            pass

    # -- sending ------------------------------------------------------------------

    def send(self, chat_id: str, text: str, buttons: list[tuple[str, str]] | None = None) -> None:
        pieces = split_message(text, self.limit) or ["…"]
        for i, piece in enumerate(pieces):
            body: dict = {"content": piece, "allowed_mentions": {"parse": []}}
            if buttons and i == len(pieces) - 1:
                body["components"] = [{"type": 1, "components": [
                    # Allow green and Deny red; a question's choices blue, then grey.
                    {"type": 2, "style": (1 if n == 0 else 2) if data.startswith("q:") else (3 if n == 0 else 4),
                     "label": label[:80], "custom_id": data}
                    for n, (label, data) in enumerate(buttons)]}]
            self.rest("POST", f"/channels/{chat_id}/messages", body)

    def typing(self, chat_id: str) -> None:
        self.rest("POST", f"/channels/{chat_id}/typing", _wait=10)

    def ask(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None:
        self.send(chat_id, text, buttons)
