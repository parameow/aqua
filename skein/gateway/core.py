"""The messaging gateway: talk to Skein from Telegram or Discord.

Each conversation (a direct chat, or a channel where you mention the bot) gets its own Skein
chat, saved like any other, so it also shows up in the app. Only people you've let in can use
it: anyone else gets a six-digit code, and you allow it in the app (Settings, Connections).
When Skein wants to run a command or change a file, it asks with Allow and Deny buttons."""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..cloud import CONTEXT as SKEIN_CONTEXT
from ..config import Config
from ..session import Session, user_text
from .store import PLATFORMS, GatewayStore

APPROVAL_TIMEOUT = 15 * 60
MAX_QUEUE = 5
YES = {"yes", "y", "allow", "ok", "okay", "sure", "go", "go ahead", "do it", "approve", "👍"}
NO = {"no", "n", "deny", "stop", "don't", "dont", "cancel", "nope", "👎"}

HELP = """\
Talk to me like you would in the app. I can run commands, work with files, search the web and remember things.

/new — start a fresh chat
/stop — stop what I'm doing
/retry — answer your last message again
/undo — forget your last message and my answer
/title — see or rename this chat
/usage — how much of the model's memory this chat uses
/status — what I'm using and whether I'm busy
/model — see or change the model
/personality — see or change my personality
/sethome — send scheduled results to this chat
/help — this message"""


@dataclass
class Incoming:
    platform: str
    chat_id: str
    user_id: str
    user_name: str
    text: str
    images: list[dict] = field(default_factory=list)
    # A voice message: fetches the recording (only called for people who are allowed in).
    voice: Callable[[], bytes | None] | None = None
    voice_suffix: str = ".ogg"


class Adapter:
    """One messaging service. Subclasses fill in the transport."""

    platform = ""
    limit = 4000

    def __init__(self, gateway: "Gateway", token: str):
        self.gateway = gateway
        self.token = token
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None
        self.bot_name = ""

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name=f"skein-{self.platform}", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            self.run()
        except Exception as e:  # noqa: BLE001 - report, don't crash the app
            self.gateway.set_status(self.platform, "error", f"{type(e).__name__}: {e}")

    def stop(self) -> None:
        self.stopped.set()

    def run(self) -> None:
        raise NotImplementedError

    def send(self, chat_id: str, text: str) -> None:
        raise NotImplementedError

    def typing(self, chat_id: str) -> None:
        pass

    def ask(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None:
        """Send a question with buttons; a press comes back through gateway.button()."""
        self.send(chat_id, text + "\n\nReply yes or no.")


class ChatUI:
    """The agent's UI for one conversation: replies go back as chat messages."""

    surface = "chat"

    def __init__(self, runner: "ChatRunner"):
        self.runner = runner
        self.buffer: list[str] = []
        self.notices: list[str] = []

    @property
    def origin(self) -> str:
        return self.runner.key

    def cancelled(self) -> bool:
        return self.runner.stop.is_set()

    def _check(self) -> None:
        if self.runner.stop.is_set():
            raise KeyboardInterrupt

    def text(self, delta: str) -> None:
        self._check()
        self.buffer.append(delta)

    def thinking(self, delta: str) -> None:
        self._check()

    def block_end(self) -> None:
        pass

    def flush(self) -> None:
        text = "".join(self.buffer).strip()
        self.buffer = []
        if text:
            self.runner.say(text)

    def tool_call(self, name: str, args: dict) -> None:
        self._check()
        self.flush()  # "Let me check…" goes out before the work starts

    def tool_progress(self, text: str) -> None:
        pass

    def tool_result(self, name: str, output: str, is_error: bool) -> None:
        self._check()

    def server_tool(self, name: str, args: dict) -> None:
        pass

    def notice(self, message: str) -> None:
        self.notices.append(message)

    def approve(self, description: str) -> bool:
        return self.runner.ask_approval(description)

    def ask(self, question: str, choices: list) -> str | None:
        return self.runner.ask_question(question, choices)


class ChatRunner:
    """Runs one conversation's messages, one at a time, in its own thread."""

    def __init__(self, gateway: "Gateway", platform: str, chat_id: str):
        self.gateway = gateway
        self.platform = platform
        self.chat_id = chat_id
        self.key = f"{platform}:{chat_id}"
        self.queue: list[tuple[str, list[dict]]] = []
        self.lock = threading.Lock()
        self.busy = False
        self.stop = threading.Event()
        self.agent: Any = None
        self.saved_mtime = 0.0
        self.approvals: dict[str, dict] = {}
        self.questions: dict[str, dict] = {}
        self.ui = ChatUI(self)

    # -- sending ------------------------------------------------------------------

    def adapter(self) -> Adapter | None:
        return self.gateway.adapters.get(self.platform)

    def say(self, text: str) -> None:
        a = self.adapter()
        if a is not None:
            try:
                a.send(self.chat_id, text)
            except Exception as e:  # noqa: BLE001
                self.gateway.set_status(self.platform, "error", f"Couldn't send a message: {e}")

    # -- work ---------------------------------------------------------------------

    def submit(self, text: str, images: list[dict]) -> None:
        with self.lock:
            if self.busy:
                if len(self.queue) >= MAX_QUEUE:
                    self.say("I've got a few messages waiting already. Send /stop to cancel what I'm doing.")
                    return
                self.queue.append((text, images))
                self.say("Got it. I'll do that when I finish this one (/stop to cancel).")
                return
            self.busy = True
            self.queue.append((text, images))
        threading.Thread(target=self._work, name=f"skein-chat-{self.key}", daemon=True).start()

    def _work(self) -> None:
        while True:
            with self.lock:
                if not self.queue:
                    self.busy = False
                    return
                text, images = self.queue.pop(0)
            self.stop.clear()
            self._turn(text, images)

    def _ensure_agent(self, ui: ChatUI) -> Any:
        sid = self.gateway.store.session_for(self.key)
        if self.agent is not None and self.agent.session.id == sid:
            path = self.agent.session.path
            # Continued in the app since our last turn: pick up its changes.
            if path.exists() and path.stat().st_mtime > self.saved_mtime + 0.001:
                self.agent = None
        if self.agent is None or self.agent.session.id != sid:
            session = None
            if sid:
                try:
                    session = Session.load(self.gateway.config, sid)
                except (OSError, ValueError):
                    session = None
            self.agent = self.gateway.make_agent(session, ui)
            if session is None:
                self.agent.session.source = self.platform
                self.gateway.store.set_session(self.key, self.agent.session.id)
        self.agent.ui = ui
        return self.agent

    def _turn(self, text: str, images: list[dict]) -> None:
        ui = self.ui
        ui.buffer, ui.notices = [], []
        typing_done = threading.Event()

        def keep_typing() -> None:
            a = self.adapter()
            while a is not None and not typing_done.is_set():
                try:
                    a.typing(self.chat_id)
                except Exception:  # noqa: BLE001
                    pass
                typing_done.wait(4)

        threading.Thread(target=keep_typing, daemon=True).start()
        try:
            agent = self._ensure_agent(ui)
            agent.run(text, images=images)
            ui.flush()
        except KeyboardInterrupt:
            ui.buffer = []
            ui.notices.append("Stopped.")
        except Exception as e:  # noqa: BLE001 - every failure must reach the chat
            from ..errors import friendly_error

            explained = friendly_error(e, self.gateway.config.active_model)
            ui.flush()
            ui.notices.append(explained[0] if explained else f"Something went wrong: {type(e).__name__}: {e}")
        finally:
            typing_done.set()
            if self.agent is not None:
                try:
                    self.saved_mtime = self.agent.session.path.stat().st_mtime
                except OSError:
                    pass
        for n in ui.notices:
            self.say(n)
        self.gateway.emit("gateway_chat", key=self.key)

    def last_turn(self) -> tuple[int, str] | None:
        """(index, text) of the last message the user typed in this chat, if any."""
        agent = self._ensure_agent(self.ui)
        msgs = agent.session.messages
        for i in range(len(msgs) - 1, -1, -1):
            if msgs[i].get("role") == "user":
                text = user_text(msgs[i].get("content"))
                if text is not None:
                    return i, text
        return None

    def forget_last_turn(self) -> str | None:
        """Remove the last message the user typed and everything after. Returns its text."""
        found = self.last_turn()
        if found is None:
            return None
        index, text = found
        session = self.agent.session
        session.drop_from(index)
        session.save()
        self.saved_mtime = session.path.stat().st_mtime
        self.gateway.emit("gateway_chat", key=self.key)
        return text

    def new_chat(self) -> None:
        self.gateway.store.set_session(self.key, "")
        self.agent = None

    # -- approvals ----------------------------------------------------------------

    def ask_approval(self, description: str) -> bool:
        approval_id = secrets.token_hex(4)
        done = threading.Event()
        entry = {"event": done, "decision": None}
        self.approvals[approval_id] = entry
        desc = description if len(description) <= 1500 else description[:1500] + "\n…"
        a = self.adapter()
        if a is None:
            return False
        a.ask(self.chat_id, f"I'd like to do this:\n\n{desc}\n\nAllow it?",
              [("Allow", f"a:{approval_id}:allow"), ("Deny", f"a:{approval_id}:deny")])
        end = time.monotonic() + APPROVAL_TIMEOUT
        try:
            while not done.wait(0.2):
                if self.stop.is_set():
                    raise KeyboardInterrupt
                if time.monotonic() > end:
                    self.say("No answer, so I didn't do it.")
                    return False
        finally:
            self.approvals.pop(approval_id, None)
        return entry["decision"] == "allow"

    def ask_question(self, question: str, choices: list) -> str | None:
        self.ui_flush()
        qid = secrets.token_hex(4)
        done = threading.Event()
        entry = {"event": done, "answer": None, "choices": list(choices)}
        self.questions[qid] = entry
        a = self.adapter()
        if a is None:
            self.questions.pop(qid, None)
            return None
        text = f"❓ {question}"
        if choices:
            text += "\n\n" + "\n".join(f"{i}. {c}" for i, c in enumerate(choices, 1))
            text += "\n\nTap one, or reply with your own answer."
            a.ask(self.chat_id, text, [(c[:60], f"q:{qid}:{i}") for i, c in enumerate(choices)])
        else:
            a.send(self.chat_id, text)
        end = time.monotonic() + APPROVAL_TIMEOUT
        try:
            while not done.wait(0.2):
                if self.stop.is_set():
                    raise KeyboardInterrupt
                if time.monotonic() > end:
                    self.say("No answer, so I'll decide myself.")
                    return None
        finally:
            self.questions.pop(qid, None)
        return entry["answer"]

    def answer(self, qid: str | None, answer: str) -> bool:
        """Answer a question (the newest one when qid is None)."""
        if qid is None:
            qid = next(reversed(self.questions), None) if self.questions else None
        entry = self.questions.get(qid or "")
        if entry is None:
            return False
        entry["answer"] = answer
        entry["event"].set()
        return True

    def ui_flush(self) -> None:
        ui = getattr(self.agent, "ui", None)
        if ui is not None and hasattr(ui, "flush"):
            ui.flush()

    def resolve(self, approval_id: str | None, decision: str) -> bool:
        """Answer an approval (the newest one when approval_id is None)."""
        if approval_id is None:
            approval_id = next(reversed(self.approvals), None) if self.approvals else None
        entry = self.approvals.get(approval_id or "")
        if entry is None:
            return False
        entry["decision"] = decision
        entry["event"].set()
        return True


class Gateway:
    def __init__(
        self,
        config: Config,
        emit: Callable[..., None] | None = None,
        agent_factory: Callable[[Session | None, ChatUI], Any] | None = None,
        store: GatewayStore | None = None,
    ):
        self.config = config
        self.store = store or GatewayStore(config.home)
        self._emit = emit or (lambda *_a, **_k: None)
        self._agent_factory = agent_factory
        self._client = None
        self.adapters: dict[str, Adapter] = {}
        self.runners: dict[str, ChatRunner] = {}
        self.status: dict[str, dict] = {}
        self._lock = threading.Lock()
        # Set to the platform classes by start(); tests swap in fakes.
        self.adapter_classes: dict[str, type] = {}

    def emit(self, type: str, **data) -> None:
        try:
            self._emit(type, **data)
        except Exception:  # noqa: BLE001
            pass

    # -- running ------------------------------------------------------------------

    def start(self) -> None:
        if not self.adapter_classes:
            from .discord_bot import DiscordAdapter
            from .telegram import TelegramAdapter

            self.adapter_classes = {"telegram": TelegramAdapter, "discord": DiscordAdapter}
        for platform in PLATFORMS:
            self.restart(platform)

    def restart(self, platform: str) -> None:
        with self._lock:
            old = self.adapters.pop(platform, None)
            if old is not None:
                old.stop()
            token = self.store.token(platform)
            cls = self.adapter_classes.get(platform)
            if not token or cls is None:
                self.status[platform] = {"state": "off", "error": "", "bot": ""}
                self.emit("gateway")
                return
            adapter = cls(self, token)
            self.adapters[platform] = adapter
            self.status[platform] = {"state": "connecting", "error": "", "bot": ""}
        adapter.start()
        self.emit("gateway")

    def stop(self) -> None:
        with self._lock:
            for a in self.adapters.values():
                a.stop()
            for r in self.runners.values():
                r.stop.set()

    def set_status(self, platform: str, state: str, error: str = "", bot: str = "") -> None:
        prev = self.status.get(platform, {})
        self.status[platform] = {"state": state, "error": error, "bot": bot or prev.get("bot", "")}
        self.emit("gateway")

    def make_agent(self, session: Session | None, ui: ChatUI) -> Any:
        if self._agent_factory is not None:
            return self._agent_factory(session, ui)
        from ..agent import Agent

        client = None
        if not self.config.open_model:
            if self._client is None:
                from ..cloud import claude_client

                self._client = claude_client(self.config)
            client = self._client
        start = Path(self.config.ui_cwd).expanduser() if self.config.ui_cwd else Path.home()
        return Agent(self.config, client, ui, cwd=start if start.is_dir() else Path.home(), session=session)

    def runner(self, platform: str, chat_id: str) -> ChatRunner:
        key = f"{platform}:{chat_id}"
        with self._lock:
            if key not in self.runners:
                self.runners[key] = ChatRunner(self, platform, chat_id)
            return self.runners[key]

    # -- incoming -----------------------------------------------------------------

    def _hear(self, msg: Incoming, adapter: "Adapter") -> None:
        """Turn a voice message into text, then handle it like a typed one."""
        from .. import voice

        if not voice.available(self.config):
            adapter.send(msg.chat_id, "I can't listen to voice messages yet. To turn them on, open the Skein app "
                                      "on the computer: Connections → Voice messages.")
            return
        try:
            adapter.typing(msg.chat_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            audio = msg.voice() if msg.voice else None
            heard = voice.transcribe(self.config, audio, msg.voice_suffix) if audio else ""
        except Exception as e:  # noqa: BLE001
            adapter.send(msg.chat_id, f"I couldn't make out that voice message ({e}).")
            return
        if not heard:
            adapter.send(msg.chat_id, "I couldn't hear any words in that voice message.")
            return
        adapter.send(msg.chat_id, f"🎤 “{heard if len(heard) <= 400 else heard[:400] + '…'}”")
        text = (msg.text + "\n\n" if msg.text else "") + heard
        self.handle(Incoming(msg.platform, msg.chat_id, msg.user_id, msg.user_name, text, msg.images))

    def handle(self, msg: Incoming) -> None:
        """A message arrived from one of the services."""
        adapter = self.adapters.get(msg.platform)
        if adapter is None or (not msg.text.strip() and not msg.images and msg.voice is None):
            return
        if not self.store.allowed(msg.platform, msg.user_id):
            code, new = self.store.request(msg.platform, msg.user_id, msg.user_name or "Someone", msg.chat_id)
            if code:
                adapter.send(msg.chat_id, (
                    "Hi! I'm a Skein assistant, and I only talk to people my owner has let in.\n\n"
                    f"To get in, open the Skein app on the computer it runs on, go to Settings → Connections, "
                    f"and allow code {code[:3]} {code[3:]}."
                ))
                if new:
                    self.emit("gateway_request", platform=msg.platform, name=msg.user_name, code=code)
                    self.emit("gateway")
            return
        if self.store.home(msg.platform) == "":
            self.store.set_home(msg.platform, msg.chat_id)
        if msg.voice is not None:
            threading.Thread(target=self._hear, args=(msg, adapter), daemon=True).start()
            return
        runner = self.runner(msg.platform, msg.chat_id)
        text = msg.text.strip()
        word = text.lower().strip(" .!")
        if runner.approvals and not msg.images and (word in YES or word in NO):
            runner.resolve(None, "allow" if word in YES else "deny")
            return
        if runner.questions and text and not text.startswith("/"):
            runner.answer(None, text)
            return
        if text.startswith("/"):
            if self._command(runner, text):
                return
        runner.submit(text, msg.images)

    def button(self, platform: str, chat_id: str, user_id: str, data: str) -> str:
        """A button was pressed. Returns the line to show in place of the buttons."""
        if not self.store.allowed(platform, user_id):
            return ""
        runner = self.runners.get(f"{platform}:{chat_id}")
        q = re.fullmatch(r"q:([0-9a-f]{8}):(\d)", data or "")
        if q:
            entry = runner.questions.get(q.group(1)) if runner else None
            choices = (entry or {}).get("choices") or []
            n = int(q.group(2))
            if entry is None or n >= len(choices) or not runner.answer(q.group(1), choices[n]):
                return "This question has expired."
            return f"👉 {choices[n]}"
        m = re.fullmatch(r"a:([0-9a-f]{8}):(allow|deny)", data or "")
        if not m:
            return ""
        if runner is None or not runner.resolve(m.group(1), m.group(2)):
            return "This request has expired."
        return "✅ Allowed" if m.group(2) == "allow" else "❌ Denied"

    def _command(self, runner: ChatRunner, text: str) -> bool:
        """Handle /commands. Returns False to treat the text as a normal message."""
        head, _, rest = text.partition(" ")
        cmd = head[1:].split("@", 1)[0].lower()
        rest = rest.strip()
        cfg = self.config
        if cmd in ("start", "help"):
            quick = cfg.quick_commands or {}
            extra = "".join(f"\n/{name} — {str(p)[:50]}" for name, p in list(quick.items())[:20])
            runner.say(HELP + extra)
        elif cmd == "new":
            if runner.busy:
                runner.say("I'm still working. Send /stop first.")
            else:
                runner.new_chat()
                runner.say("Started a new chat.")
        elif cmd == "stop":
            if runner.busy:
                runner.stop.set()
                with runner.lock:
                    runner.queue.clear()
            else:
                runner.say("I'm not doing anything right now.")
        elif cmd in ("retry", "undo"):
            if runner.busy:
                runner.say("I'm still working. Send /stop first.")
                return True
            text = runner.forget_last_turn()
            if text is None:
                runner.say("There's nothing to " + ("try again." if cmd == "retry" else "undo yet."))
            elif cmd == "retry":
                runner.submit(text, [])
            else:
                shown = text if len(text) <= 200 else text[:200] + "…"
                runner.say(f"Forgot your last message and my answer:\n\n“{shown}”\n\n"
                           "Files I changed stay changed; the app's Undo buttons can put them back.")
        elif cmd == "title":
            if runner.busy and rest:
                runner.say("I'm still working. Send /stop first.")
                return True
            session = runner._ensure_agent(runner.ui).session
            if not rest:
                runner.say(f"This chat is called “{session.title or 'New chat'}”. Rename it with /title new name.")
            else:
                session.title = " ".join(rest.split())[:120]
                session.save()
                runner.saved_mtime = session.path.stat().st_mtime
                runner.say(f"Renamed to “{session.title}”.")
                self.emit("gateway_chat", key=runner.key)
        elif cmd == "usage":
            agent = runner._ensure_agent(runner.ui)
            u = agent.usage
            size = agent.context_tokens
            limit = {"ollama": cfg.ollama_num_ctx, "skein": SKEIN_CONTEXT}.get(cfg.provider, 1_000_000)
            line = (f"This chat fills about {size:,} of {limit:,} tokens of the model's memory "
                    f"({min(100, round(100 * size / limit)) if limit else 0}%)." if size
                    else "No replies yet since I last started, so I can't measure this chat yet.")
            spent = f"\nSince I started: {u['input'] + u['cache_read'] + u['cache_write']:,} tokens read, {u['output']:,} written."
            runner.say(line + (spent if any(u.values()) else "") + "\nSend /new to start fresh if it gets slow.")
        elif cmd == "sethome":
            self.store.set_home(runner.platform, runner.chat_id)
            runner.say("Done: scheduled tasks that report to " + runner.platform.capitalize() + " will come to this chat.")
            self.emit("gateway")
        elif cmd == "status":
            where = {"ollama": "on this computer, via Ollama", "skein": "the Skein model, on Skein Cloud"}.get(
                cfg.provider, "Claude, from your Skein plan" if cfg.claude_from_plan else "Claude, via the Anthropic API")
            asks = "asks before acting" if cfg.approvals != "auto" else "acts without asking"
            runner.say(f"Model: {cfg.active_model} ({where})\nPersonality: {cfg.personality}\n"
                       f"It {asks}.\n{'Working on something now.' if runner.busy else 'Idle.'}")
        elif cmd == "model":
            if cfg.provider == "skein":
                runner.say("Using the Skein model on Skein Cloud. Change models in the app's Settings.")
            elif not rest:
                runner.say(f"Using {cfg.active_model}. Change it with /model name, e.g. /model "
                           + ("qwen3:14b" if cfg.provider == "ollama" else "claude-sonnet-5-5"))
            elif runner.busy:
                runner.say("I'm still working. Send /stop first.")
            else:
                key = "ollama_model" if cfg.provider == "ollama" else "model"
                cfg.save_overrides({key: rest.split()[0]})
                runner.new_chat()
                runner.say(f"Now using {cfg.active_model}. Started a new chat.")
                self.emit("settings")
        elif cmd == "personality":
            from ..prompt import PERSONALITIES

            if not rest or rest.lower() not in PERSONALITIES:
                names = ", ".join(PERSONALITIES)
                runner.say(f"Personality: {cfg.personality}. Choose one with /personality name: {names}.")
            else:
                cfg.save_overrides({"personality": rest.lower()})
                if not runner.busy:
                    runner.new_chat()
                runner.say(f"Personality set to {rest.lower()}. It starts with the next new chat"
                           + ("." if runner.busy else ", which I've just started."))
                self.emit("settings")
        elif cmd in (cfg.quick_commands or {}):
            runner.submit((str(cfg.quick_commands[cmd]) + (f"\n\n{rest}" if rest else "")).strip(), [])
        else:
            return False
        return True

    # -- outgoing -----------------------------------------------------------------

    def send_to(self, target: str, text: str) -> bool:
        """Send a message to "telegram:<chat>" or "discord:<channel>" (or just the platform:
        its home chat). Returns False when that connection isn't running."""
        platform, _, chat_id = target.partition(":")
        chat_id = chat_id or self.store.home(platform)
        adapter = self.adapters.get(platform)
        if adapter is None or not chat_id or self.status.get(platform, {}).get("state") != "connected":
            return False
        try:
            adapter.send(chat_id, text)
        except Exception:  # noqa: BLE001
            return False
        return True

    def public(self) -> dict:
        data = self.store.public()
        data["status"] = {p: self.status.get(p, {"state": "off", "error": "", "bot": ""}) for p in PLATFORMS}
        return data


def acquire_lock(home: Path):
    """Only one copy of Skein may run the connections and the scheduler (two would both answer
    every message). Returns an open file holding the lock, or None if another copy has it."""
    home.mkdir(parents=True, exist_ok=True)
    f = open(home / "background.lock", "a+")  # noqa: SIM115 - held for the life of the process
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
