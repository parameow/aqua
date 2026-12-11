"""The agent loop: send the conversation to Claude, run the tools it asks
for, send back the results, and repeat until it answers."""

from __future__ import annotations

import dataclasses
import queue
import threading
import time
from pathlib import Path
from typing import Any, Protocol

from .checkpoints import Checkpoints
from .config import Config
from .memory import MemoryStore
from . import billing, context_files, review, team
from .prompt import build_system_prompt
from .session import NOTE_PREFIX, Session, dump_block
from .skills import SkillStore
from .tools import ToolContext, build_registry, safe_folders, server_tools
from .tools.danger import is_danger

MAX_TOOL_ROUNDS = 90
MAX_PAUSE_RESUMES = 10
MAX_JSON_RETRIES = 2

FALLBACK_BETA = "server-side-fallback-2026-07-01"
COMPACTION_BETA = "compact-2026-01-12"


class UI(Protocol):
    """What the agent needs from whatever is displaying it."""

    def text(self, delta: str) -> None: ...
    def thinking(self, delta: str) -> None: ...
    def block_end(self) -> None: ...
    def tool_call(self, name: str, args: dict) -> None: ...
    def tool_result(self, name: str, output: str, is_error: bool) -> None: ...
    def server_tool(self, name: str, args: dict) -> None: ...
    def notice(self, message: str) -> None: ...
    def approve(self, description: str) -> bool: ...


class Agent:
    def __init__(
        self,
        config: Config,
        client: Any,
        ui: UI,
        cwd: Path | None = None,
        session: Session | None = None,
        backend: Any = None,
    ):
        self.config = config
        self.client = client
        if backend is None and config.provider == "ollama":
            from .ollama import OllamaBackend

            backend = OllamaBackend(config)
        self.backend = backend
        if config.provider == "ollama":
            # Local models have small context windows: keep tool output short.
            config.max_tool_output = min(config.max_tool_output, 8000)
        self.ui = ui
        self.session = session or Session(config)
        # A chat keeps the folder it was started in, when that folder still exists.
        saved = Path(self.session.cwd).expanduser() if self.session.cwd else None
        self.cwd = (saved if saved is not None and saved.is_dir() else (cwd or Path.cwd())).resolve()
        self.session.cwd = str(self.cwd)
        config.ensure_dirs()
        self.memory = MemoryStore(config)
        self.skills = SkillStore(config)
        self.registry = build_registry(self.memory, self.skills, config.disabled_tools)
        if not self.session.system:
            web = self.web_enabled
            project = context_files.load(self.cwd)
            for path, why in project.blocked.items():
                ui.notice(f"Didn't read {path}: it contains suspicious instructions ({', '.join(why)}).")
            self.session.system = build_system_prompt(
                self.memory, self.skills, self.cwd, web=web,
                team_section=team.prompt_section(config) if config.tool_enabled("team") else "",
                surface=getattr(ui, "surface", "terminal"),
                personality=config.personality, soul=config.soul(),
                recall=config.tool_enabled("recall"), schedule=config.tool_enabled("schedule"),
                project=project.text, safe_folders=safe_folders.chosen(config),
            )
        self.checkpoints = Checkpoints(config.home, self.session.id)
        # The tool call running now (its file changes are saved under this id).
        self.current_tool_id = ""
        self.last_tool_id = ""
        self.last_undoable = False
        self.ctx = ToolContext(
            config=config,
            cwd=self.cwd,
            approve=self._approve,
            cancelled=getattr(ui, "cancelled", lambda: False),
            progress=getattr(ui, "tool_progress", lambda _text: None),
            checkpoint=lambda path: self.checkpoints.before(self.current_tool_id, path),
            origin=getattr(ui, "origin", "app" if getattr(ui, "surface", "") == "app" else "terminal"),
            session_id=self.session.id,
            session=self.session,
            ask=getattr(ui, "ask", None),
        )
        self.max_rounds = MAX_TOOL_ROUNDS
        self._reviewing = False
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        # Where this agent's spending is counted on the Billing page (None: the chat's source).
        self.billing_source: str | None = None
        self._last_cost = 0.0
        # How much of the context window the last request filled, in tokens.
        self.context_tokens = 0

    @property
    def web_enabled(self) -> bool:
        cfg = self.config
        return cfg.web_tools and cfg.tool_enabled("web") and cfg.provider != "ollama"

    # -- approvals ------------------------------------------------------------

    def _approve(self, description: str) -> bool:
        if self.config.approvals == "auto" and not is_danger(description):
            return True
        return self.ui.approve(description)

    # -- request --------------------------------------------------------------

    def request_params(self) -> dict:
        cfg = self.config
        thinking: dict = {"type": "adaptive"}
        if cfg.show_thinking:
            thinking["display"] = "summarized"
        params: dict = {
            "model": cfg.model,
            "max_tokens": cfg.max_tokens,
            # One explicit breakpoint on the frozen system prompt (tools render
            # before it, so they're cached too) plus automatic caching for the
            # growing conversation tail.
            "system": [
                {"type": "text", "text": self.session.system, "cache_control": {"type": "ephemeral"}}
            ],
            "cache_control": {"type": "ephemeral"},
            "tools": self.registry.definitions() + server_tools(self.web_enabled),
            "thinking": thinking,
            "output_config": {"effort": cfg.effort},
            "messages": self.session.messages,
        }
        betas = []
        if cfg.refusal_fallback:
            betas.append(FALLBACK_BETA)
            params["fallbacks"] = "default"
        if cfg.compaction:
            betas.append(COMPACTION_BETA)
            params["context_management"] = {"edits": [{"type": "compact_20260112"}]}
        if betas:
            params["betas"] = betas
        if self.session.container_id:
            params["container"] = self.session.container_id
        return params

    def _stream_once(self) -> Any:
        """Stream one model response, showing it as it arrives."""
        if self.backend is not None:
            return self.backend.stream(
                self.session.system,
                self.session.messages,
                self.registry.definitions(),
                self.ui,
                self.config.show_thinking,
            )
        with self.client.beta.messages.stream(**self.request_params()) as stream:
            for event in stream:
                etype = getattr(event, "type", None)
                if etype == "text":
                    self.ui.text(event.text)
                elif etype == "thinking" and self.config.show_thinking:
                    self.ui.thinking(event.thinking)
                elif etype == "content_block_stop":
                    block = getattr(event, "content_block", None)
                    btype = getattr(block, "type", None)
                    if btype == "server_tool_use":
                        self.ui.server_tool(block.name, dict(block.input or {}))
                    elif btype in ("text", "thinking"):
                        self.ui.block_end()
            return stream.get_final_message()

    def _next_response(self) -> Any:
        for attempt in range(MAX_JSON_RETRIES + 1):
            try:
                return self._stream_once()
            except ValueError:
                # The SDK couldn't parse a streamed tool input at all. No
                # tool_use block to answer, so re-issue the turn (bounded).
                # API errors aren't ValueError and propagate to the caller.
                if attempt == MAX_JSON_RETRIES:
                    raise
                self.ui.notice("Malformed tool input from the model; retrying.")
        raise AssertionError("unreachable")

    def _check_budget(self) -> None:
        """Before each Claude request: stop if it would pass the month's limit."""
        if self.config.provider == "ollama":
            return
        warning = billing.check(self.config, self._last_cost)
        if warning:
            self.ui.notice(warning)

    def _track_usage(self, response: Any) -> None:
        u = getattr(response, "usage", None)
        if u is None:
            return
        if self.config.provider != "ollama":
            this = {"input": getattr(u, "input_tokens", 0) or 0, "output": getattr(u, "output_tokens", 0) or 0,
                    "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                    "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}
            source = self.billing_source or getattr(self.session, "source", "") or getattr(self.ctx, "origin", "app")
            model = getattr(response, "model", None)
            self._last_cost = billing.record_request(
                self.config, session_id=self.session.id, source=source,
                model=model if isinstance(model, str) and model else self.config.model, usage=this,
                title=self.session.title if source == "schedule" else "",
            )
        self.usage["input"] += getattr(u, "input_tokens", 0) or 0
        self.usage["output"] += getattr(u, "output_tokens", 0) or 0
        self.usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.context_tokens = (
            (getattr(u, "input_tokens", 0) or 0)
            + (getattr(u, "cache_read_input_tokens", 0) or 0)
            + (getattr(u, "cache_creation_input_tokens", 0) or 0)
            + (getattr(u, "output_tokens", 0) or 0)
        )

    # -- the loop -------------------------------------------------------------

    def run(self, user_text: str, images: list[dict] | None = None, notes: list[str] | None = None) -> str:
        """Handle one user message. Returns the final text reply.

        images: [{"media_type": "image/png", "data": <base64>}]. notes: things the
        app tells the model alongside the message (e.g. that a change was undone)."""
        if not self.session.title:
            first = user_text.strip().splitlines()[0][:80] if user_text.strip() else ""
            self.session.title = first or ("Image" if images else "")
        content: str | list = user_text
        if images or notes:
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": im["media_type"], "data": im["data"]}}
                for im in images or []
            ]
            content += [{"type": "text", "text": f"{NOTE_PREFIX}{n})"} for n in notes or []]
            if user_text.strip():
                content.append({"type": "text", "text": user_text})
        self.session.messages.append({"role": "user", "content": content})
        self.session.save()

        pauses = 0
        final_text = ""
        tool_calls = 0
        for _round in range(self.max_rounds):
            self._check_budget()
            response = self._next_response()
            self._track_usage(response)
            container = getattr(response, "container", None)
            if container is not None and getattr(container, "id", None):
                self.session.container_id = container.id

            if response.stop_reason == "refusal":
                # Every model in the fallback chain declined. Discard the
                # partial turn; the conversation can continue.
                details = getattr(response, "stop_details", None)
                why = getattr(details, "explanation", None) or "no details given"
                self.ui.notice(f"Claude declined this request ({why}).")
                self.session.save()
                return ""

            content = [dump_block(b) for b in response.content]
            if getattr(response, "thinking", ""):
                self.session.thinking[str(len(self.session.messages))] = response.thinking
            self.session.messages.append({"role": "assistant", "content": content})
            self.session.authors[str(len(self.session.messages) - 1)] = f"{self.config.provider}:{self.config.active_model}"
            self.session.save()
            final_text = "".join(b.text for b in response.content if b.type == "text")

            if response.stop_reason == "pause_turn":
                # A server tool (web search/fetch) hit its iteration limit:
                # send the turn back unchanged and the server resumes it.
                pauses += 1
                if pauses > MAX_PAUSE_RESUMES:
                    self.ui.notice("Stopped: the turn kept pausing.")
                    return final_text
                continue

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                if response.stop_reason == "max_tokens":
                    self.ui.notice("Reply cut off at the output token limit.")
                review.after_turn(self, tool_calls)
                return final_text
            tool_calls += len(tool_uses)

            results = self._run_tools(tool_uses, truncated=response.stop_reason == "max_tokens")
            self.session.messages.append({"role": "user", "content": results})
            self.session.save()

        self.ui.notice(f"Stopped after {self.max_rounds} tool rounds. Say 'continue' to keep going.")
        return final_text

    # Tools that may run side by side when the model asks for several in one reply: helpers
    # work in their own processes and only report back, so independent ones needn't queue.
    PARALLEL = {"delegate"}

    def _run_tools(self, tool_uses: list, truncated: bool) -> list[dict]:
        done: dict[str, tuple[str, bool]] = {}
        group = [] if truncated else [b for b in tool_uses if b.name in self.PARALLEL]
        if len(group) < 2:
            group = []
        try:
            for block in tool_uses:
                if block.id in done:
                    continue
                if group and block is group[0]:
                    self._run_side_by_side(group, done)
                    continue
                if truncated:
                    # A tool input cut off at max_tokens parses as a valid but
                    # partial object, so never run it.
                    done[block.id] = (
                        "Your tool input was cut off at the output token limit and was not run. "
                        "Send smaller pieces (e.g. write a large file in several edits).",
                        True,
                    )
                    continue
                done[block.id] = self._run_one(block)
        except KeyboardInterrupt:
            # Every tool_use needs a matching tool_result, or the next request fails.
            for block in tool_uses:
                done.setdefault(block.id, ("Interrupted by the user before this finished.", True))
            self.session.messages.append({"role": "user", "content": self._results(tool_uses, done)})
            self.session.save()
            raise
        return self._results(tool_uses, done)

    @staticmethod
    def _results(tool_uses: list, done: dict) -> list[dict]:
        return [{"type": "tool_result", "tool_use_id": b.id, "content": done[b.id][0], "is_error": done[b.id][1]}
                for b in tool_uses if b.id in done]

    def _run_one(self, block) -> tuple[str, bool]:
        args = block.input if isinstance(block.input, dict) else {}
        self.current_tool_id = self.last_tool_id = block.id
        self.last_undoable = False
        self.ui.tool_call(block.name, args)
        started = time.monotonic()
        try:
            out, err = self.registry.run(block.name, block.input, self.ctx)
        finally:
            self.last_undoable = self.checkpoints.after(block.id, ok=True)
            self.current_tool_id = ""
        self.session.tool_times[block.id] = round(time.monotonic() - started, 2)
        self.ui.tool_result(block.name, out, err)
        return out, err

    def _run_side_by_side(self, group: list, done: dict) -> None:
        """Ask about each one in turn, then run the ones allowed at the same time. Each result
        is shown as soon as it's in; the model gets them all together."""
        allowed = []
        for block in group:
            args = block.input if isinstance(block.input, dict) else {}
            self.current_tool_id = self.last_tool_id = block.id
            self.ui.tool_call(block.name, args)
            refused = self.registry.prepare(block.name, block.input, self.ctx)
            self.current_tool_id = ""
            if refused is not None:
                done[block.id] = refused
                self.last_tool_id = block.id
                self.last_undoable = False
                self.ui.tool_result(block.name, *refused)
            else:
                allowed.append(block)
        finished: queue.Queue = queue.Queue()
        report = getattr(self.ui, "tool_progress_for", None)

        def work(block) -> None:
            # Each runs with its own progress line to its own card.
            ctx = dataclasses.replace(
                self.ctx, progress=(lambda text, i=block.id: report(i, text)) if report else (lambda _t: None))
            started = time.monotonic()
            try:
                result = self.registry.execute(block.name, block.input, ctx)
            except KeyboardInterrupt:
                result = ("Stopped by the user.", True)
            except BaseException as e:  # noqa: BLE001 - always report back
                result = (f"{type(e).__name__}: {e}", True)
            finished.put((block, result, round(time.monotonic() - started, 2)))

        for block in allowed:
            threading.Thread(target=work, args=(block,), name=f"skein-{block.name}", daemon=True).start()
        for _ in allowed:
            block, result, seconds = finished.get()
            done[block.id] = result
            self.session.tool_times[block.id] = seconds
            self.last_tool_id = block.id
            self.last_undoable = self.checkpoints.after(block.id, ok=True)
            self.ui.tool_result(block.name, *result)
