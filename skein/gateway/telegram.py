"""Telegram, through the Bot API (long polling: nothing to open on your router)."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request

from .core import Adapter, Incoming
from .format import split_message, telegram_html
from .net import reach_error, urlopen

MAX_VOICE = 20 * 1024 * 1024

API = "https://api.telegram.org"
MAX_IMAGE = 8_000_000


class TelegramError(Exception):
    def __init__(self, status: int, description: str):
        super().__init__(description)
        self.status = status
        self.description = description


class TelegramAdapter(Adapter):
    platform = "telegram"
    limit = 3800  # Telegram allows 4096; leave room for the HTML tags
    api = API

    def __init__(self, gateway, token: str):
        super().__init__(gateway, token)
        self.username = ""
        self.bot_id = ""

    # -- HTTP ---------------------------------------------------------------------

    def call(self, method: str, _wait: float = 30, **params) -> object:
        url = f"{self.api}/bot{self.token}/{method}"
        data = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=_wait) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read())
            except ValueError:
                raise TelegramError(e.code, f"HTTP {e.code}") from None
            if e.code == 429:
                time.sleep(min(30, (body.get("parameters") or {}).get("retry_after", 3)))
            raise TelegramError(e.code, body.get("description") or f"HTTP {e.code}") from None
        if not body.get("ok"):
            raise TelegramError(400, body.get("description") or "request failed")
        return body.get("result")

    def download(self, file_id: str, limit: int = MAX_IMAGE) -> bytes | None:
        info = self.call("getFile", file_id=file_id)
        path = (info or {}).get("file_path")
        if not path or (info.get("file_size") or 0) > limit:
            return None
        with urlopen(f"{self.api}/file/bot{self.token}/{path}", timeout=60) as r:
            data = r.read(limit + 1)
        return data if len(data) <= limit else None

    # -- the loop -------------------------------------------------------------------

    def run(self) -> None:
        me = None
        while me is None:
            try:
                me = self.call("getMe", _wait=15)
            except TelegramError as e:
                msg = ("Telegram didn't accept the bot token. Copy it again from @BotFather."
                       if e.status in (401, 404) else e.description)
                self.gateway.set_status(self.platform, "error", msg)
                return
            except OSError as e:
                self.gateway.set_status(self.platform, "connecting", reach_error("Telegram", e))
                if self._wait(15):
                    return
        self.username = me.get("username") or ""
        self.bot_id = str(me.get("id") or "")
        self.bot_name = f"@{self.username}" if self.username else (me.get("first_name") or "")
        try:
            self.call("setMyCommands", commands=[
                {"command": "new", "description": "Start a fresh chat"},
                {"command": "stop", "description": "Stop what Skein is doing"},
                {"command": "retry", "description": "Answer my last message again"},
                {"command": "undo", "description": "Forget my last message and the answer"},
                {"command": "title", "description": "See or rename this chat"},
                {"command": "usage", "description": "How full this chat's memory is"},
                {"command": "status", "description": "Model and whether it's busy"},
                {"command": "model", "description": "See or change the model"},
                {"command": "personality", "description": "See or change the personality"},
                {"command": "sethome", "description": "Send scheduled results here"},
                {"command": "help", "description": "What Skein can do here"},
            ])
        except (TelegramError, OSError):
            pass
        self.gateway.set_status(self.platform, "connected", bot=self.bot_name)
        offset = None
        failures = 0
        while not self.stopped.is_set():
            try:
                updates = self.call("getUpdates", _wait=40, offset=offset, timeout=25,
                                    allowed_updates=["message", "callback_query"])
                failures = 0
            except TelegramError as e:
                if e.status in (401, 404):
                    self.gateway.set_status(self.platform, "error", "Telegram stopped accepting the bot token.")
                    return
                if e.status == 409:
                    self.gateway.set_status(self.platform, "error",
                                            "Another program is using this bot. Close it, then click Reconnect.")
                    return
                failures += 1
                if self._wait(min(60, 2 ** failures)):
                    return
                continue
            except OSError:
                failures += 1
                if failures == 3:
                    self.gateway.set_status(self.platform, "connecting", "Lost the connection to Telegram. Retrying…")
                if self._wait(min(60, 2 ** failures)):
                    return
                continue
            if self.gateway.status.get(self.platform, {}).get("state") != "connected":
                self.gateway.set_status(self.platform, "connected", bot=self.bot_name)
            for update in updates or []:
                offset = update["update_id"] + 1
                try:
                    self._update(update)
                except Exception as e:  # noqa: BLE001 - one bad update mustn't stop the bot
                    self.gateway.emit("notice", message=f"Telegram: couldn't handle a message ({e}).")

    def _wait(self, seconds: float) -> bool:
        return self.stopped.wait(seconds)

    def _update(self, update: dict) -> None:
        if "callback_query" in update:
            q = update["callback_query"]
            msg = q.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            label = self.gateway.button(self.platform, chat_id, str((q.get("from") or {}).get("id", "")), q.get("data", ""))
            try:
                self.call("answerCallbackQuery", callback_query_id=q["id"], text=label or None)
                if label and msg.get("message_id"):
                    self.call("editMessageText", chat_id=chat_id, message_id=msg["message_id"],
                              text=(msg.get("text") or "") + f"\n\n{label}")
            except (TelegramError, OSError):
                pass
            return
        msg = update.get("message")
        if not msg or (msg.get("from") or {}).get("is_bot"):
            return
        chat = msg.get("chat") or {}
        text = msg.get("text") or msg.get("caption") or ""
        if chat.get("type") != "private":
            # In a group, answer only when mentioned, replied to, or sent a command for this bot.
            mention = f"@{self.username}".lower()
            replied = str(((msg.get("reply_to_message") or {}).get("from") or {}).get("id", "")) == self.bot_id
            if mention and mention in text.lower():
                text = text.replace(f"@{self.username}", "").strip()
            elif not replied and not (text.startswith("/") and "@" not in text.split(" ", 1)[0]):
                return
        images = []
        photo = msg.get("photo")
        doc = msg.get("document") or {}
        file_id, mime = None, "image/jpeg"
        if photo:
            file_id = photo[-1]["file_id"]
        elif str(doc.get("mime_type", "")).startswith("image/") and doc.get("mime_type") in (
            "image/png", "image/jpeg", "image/gif", "image/webp"):
            file_id, mime = doc["file_id"], doc["mime_type"]
        if file_id:
            try:
                data = self.download(file_id)
                if data:
                    images.append({"media_type": mime, "data": base64.b64encode(data).decode()})
            except (TelegramError, OSError):
                pass
        sender = msg.get("from") or {}
        name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) or sender.get("username") or ""
        incoming = Incoming(self.platform, str(chat.get("id")), str(sender.get("id", "")), name, text, images)
        audio = msg.get("voice") or msg.get("audio") or msg.get("video_note")
        if audio and audio.get("file_id"):
            incoming.voice = lambda fid=audio["file_id"]: self.download(fid, MAX_VOICE)
            incoming.voice_suffix = ".mp4" if msg.get("video_note") else ".ogg" if msg.get("voice") else ".mp3"
        self.gateway.handle(incoming)

    # -- sending ------------------------------------------------------------------

    def send(self, chat_id: str, text: str, buttons: list[tuple[str, str]] | None = None) -> None:
        pieces = split_message(text, self.limit) or ["…"]
        for i, piece in enumerate(pieces):
            markup = None
            if buttons and i == len(pieces) - 1:
                keys = [{"text": label, "callback_data": data} for label, data in buttons]
                # Two buttons side by side; more (a question's choices) one per row.
                markup = {"inline_keyboard": [keys] if len(keys) <= 2 else [[k] for k in keys]}
            try:
                self.call("sendMessage", chat_id=chat_id, text=telegram_html(piece), parse_mode="HTML",
                          disable_web_page_preview=True, reply_markup=markup)
            except TelegramError as e:
                if e.status != 400:
                    raise
                # Telegram couldn't read the formatting: send it as plain text.
                self.call("sendMessage", chat_id=chat_id, text=piece, disable_web_page_preview=True,
                          reply_markup=markup)

    def typing(self, chat_id: str) -> None:
        self.call("sendChatAction", _wait=10, chat_id=chat_id, action="typing")

    def ask(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None:
        self.send(chat_id, text, buttons)
