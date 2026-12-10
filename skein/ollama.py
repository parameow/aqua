"""Run Skein on a local model through Ollama (https://ollama.com): free, private,
no API key. Uses Ollama's native /api/chat endpoint with tool calling.

Skein keeps every conversation in Claude's message format. This module
translates that history to Ollama's format for each request, and turns
Ollama's reply back into the same kind of blocks the agent loop expects.
"""

from __future__ import annotations

import json
import re
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from .config import Config

_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
_OPEN = "<think>"


class OllamaError(Exception):
    """A problem talking to Ollama, with a message meant for the user."""


@dataclass
class Block:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        if self.type == "tool_use":
            return {"type": "tool_use", "id": self.id, "name": self.name, "input": self.input}
        return {"type": "text", "text": self.text}


@dataclass
class Response:
    content: list
    stop_reason: str
    usage: Any
    container: Any = None
    stop_details: Any = None
    thinking: str = ""  # the model's reasoning, when it was shown


def normalize_host(host: str) -> str:
    if "://" not in host:
        host = "http://" + host
    parts = urlsplit(host)
    hostname = parts.hostname or "localhost"
    if hostname in ("0.0.0.0", "::"):
        hostname = "127.0.0.1"
    port = parts.port or 11434
    return f"{parts.scheme}://{hostname}:{port}"


def visible_text(raw: str) -> str:
    """Model text without <think>...</think> reasoning (some models inline it)."""
    text = _THINK_BLOCK.sub("", raw)
    start = text.find(_OPEN)
    if start != -1:  # reasoning still streaming in
        return text[:start]
    # Hold back a partial "<think>" tag at the very end.
    for n in range(len(_OPEN) - 1, 0, -1):
        if text.endswith(_OPEN[:n]):
            return text[:-n]
    return text


def tool_definitions(anthropic_tools: list[dict]) -> list[dict]:
    """Convert Skein's tool definitions to Ollama's function-tool format."""
    out = []
    for t in anthropic_tools:
        if "input_schema" not in t:  # server tools (web search) only exist on Claude
            continue
        out.append(
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
        )
    return out


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def to_ollama_messages(system: str, messages: list[dict]) -> list[dict]:
    """Translate Skein's (Claude-format) history into Ollama chat messages."""
    out: list[dict] = [{"role": "system", "content": system}]
    tool_names: dict[str, str] = {}
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            calls = []
            for b in blocks:
                if b.get("type") == "tool_use":
                    tool_names[b["id"]] = b["name"]
                    calls.append({"function": {"name": b["name"], "arguments": b.get("input") or {}}})
            msg: dict = {"role": "assistant", "content": text}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        elif role == "user":
            if isinstance(content, str):
                out.append({"role": "user", "content": content})
                continue
            texts, images = [], []
            for b in content or []:
                if b.get("type") == "image" and (b.get("source") or {}).get("type") == "base64":
                    images.append(b["source"]["data"])
                if b.get("type") == "tool_result":
                    out.append(
                        {
                            "role": "tool",
                            "content": _text_of(b.get("content")),
                            "tool_name": tool_names.get(b.get("tool_use_id", ""), ""),
                        }
                    )
                elif b.get("type") == "text":
                    texts.append(b.get("text", ""))
            if texts or images:
                msg = {"role": "user", "content": "\n".join(texts)}
                if images:  # vision models read these; others ignore them
                    msg["images"] = images
                out.append(msg)
        # Other roles (mid-conversation system messages) aren't used by Skein.
    return out


class OllamaBackend:
    """Ollama on this computer, or (cloud=True) the Skein model on Skein Cloud, which
    speaks the same chat format."""

    def __init__(self, config: Config, timeout: float = 600, cloud: bool = False):
        self.config = config
        self.cloud = cloud
        self.timeout = timeout
        if cloud:
            from . import cloud as skein_cloud

            self.host = skein_cloud.base_url(config)
            self._opener = None  # the internet: use the system's certificates and proxy
        else:
            self.host = normalize_host(config.ollama_host)
            # Talk to Ollama directly, never through an HTTP proxy.
            self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def model(self) -> str:
        return "skein" if self.cloud else self.config.ollama_model

    def _post(self, path: str, body: dict):
        headers = {"Content-Type": "application/json"}
        if self.cloud:
            from . import cloud as skein_cloud

            key = skein_cloud.key(self.config)
            if not self.host:
                raise OllamaError("Skein Cloud isn't open yet. Pick another model in Settings.")
            if not key:
                raise OllamaError("Add your Skein key on the Skein account page (More → Skein account) "
                                  "to use the Skein model.")
            headers["Authorization"] = f"Bearer {key}"
            path = "/v1/chat"
        req = urllib.request.Request(self.host + path, data=json.dumps(body).encode("utf-8"),
                                     headers=headers, method="POST")
        try:
            if self._opener is None:
                from .gateway.net import urlopen

                return urlopen(req, self.timeout)
            return self._opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
            except (ValueError, AttributeError):
                detail = ""
            if self.cloud:
                raise OllamaError(detail or f"Skein Cloud answered {e.code}. Try again in a minute.") from e
            raise OllamaError(self._explain(e.code, detail)) from e
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            if self.cloud:
                raise OllamaError("Couldn't reach Skein Cloud. Check your internet connection.") from e
            raise OllamaError(
                f"Can't reach Ollama at {self.host}. Make sure Ollama is running: open the Ollama "
                "app (or run `ollama serve` in another terminal), then try again."
            ) from e

    def _explain(self, status: int, detail: str) -> str:
        low = detail.lower()
        if "not found" in low or status == 404:
            return (
                f"The model '{self.model}' isn't downloaded yet. Run `ollama pull {self.model}`, "
                "then try again."
            )
        if "does not support tools" in low:
            return (
                f"The model '{self.model}' can't use tools, which Skein needs. Pick one that can, "
                "for example `skein -m qwen3:8b` (download it first with `ollama pull qwen3:8b`)."
            )
        return f"Ollama returned an error ({status}): {detail or 'no details'}"

    def stream(self, system: str, messages: list[dict], tools: list[dict], ui: Any, show_thinking: bool) -> Response:
        body = {
            "model": self.model,
            "messages": to_ollama_messages(system, messages),
            "tools": tool_definitions(tools),
            "stream": True,
            "options": {"num_ctx": self.config.ollama_num_ctx},
        }
        if self.cloud:
            from .cloud import CONTEXT

            body["options"] = {"num_ctx": CONTEXT}  # Skein Cloud sets its own limits
        raw = ""
        printed = 0
        thinking_open = False
        thought = ""
        calls: list[dict] = []
        done_reason = "stop"
        usage = SimpleNamespace(input_tokens=0, output_tokens=0)

        with self._post("/api/chat", body) as resp:
            for line in resp:
                line = line.strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    continue
                if chunk.get("error"):
                    raise OllamaError(self._explain(500, str(chunk["error"])))
                msg = chunk.get("message") or {}
                if msg.get("thinking") and show_thinking:
                    ui.thinking(msg["thinking"])
                    thought += msg["thinking"]
                    thinking_open = True
                if msg.get("content"):
                    if thinking_open:
                        ui.block_end()
                        thinking_open = False
                    raw += msg["content"]
                    shown = visible_text(raw)
                    if len(shown) > printed:
                        ui.text(shown[printed:])
                        printed = len(shown)
                for call in msg.get("tool_calls") or []:
                    calls.append(call)
                if chunk.get("done"):
                    done_reason = chunk.get("done_reason") or "stop"
                    usage.input_tokens = chunk.get("prompt_eval_count", 0) or 0
                    usage.output_tokens = chunk.get("eval_count", 0) or 0

        if show_thinking and not thought:  # some models write their reasoning inline
            thought = "\n".join(m.strip() for m in re.findall(r"<think>(.*?)</think>", raw, re.DOTALL))
        text = _THINK_BLOCK.sub("", raw).strip()
        if printed:
            ui.block_end()
        content: list[Block] = []
        if text:
            content.append(Block(type="text", text=text))
        for call in calls:
            fn = call.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except ValueError:
                    args = {"_raw": args}
            content.append(
                Block(
                    type="tool_use",
                    id="toolu_" + secrets.token_hex(8),
                    name=fn.get("name", ""),
                    input=args if isinstance(args, dict) else {},
                )
            )
        if calls:
            stop = "tool_use"
        elif done_reason == "length":
            stop = "max_tokens"
        else:
            stop = "end_turn"
        return Response(content=content, stop_reason=stop, usage=usage, thinking=thought.strip())


def list_models(host: str, timeout: float = 2.0) -> list[dict]:
    """The models installed in Ollama (GET /api/tags), newest first.

    Raises OllamaError if Ollama can't be reached."""
    base = normalize_host(host)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/api/tags", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError, ValueError) as e:
        raise OllamaError(f"Can't reach Ollama at {base}.") from e
    models = []
    for m in data.get("models") or []:
        details = m.get("details") or {}
        models.append(
            {
                "name": m.get("name") or m.get("model") or "",
                "size": m.get("size") or 0,
                "parameter_size": details.get("parameter_size") or "",
                "quantization": details.get("quantization_level") or "",
                "family": details.get("family") or "",
                "modified_at": m.get("modified_at") or "",
            }
        )
    models.sort(key=lambda m: m["modified_at"], reverse=True)
    return [m for m in models if m["name"]]
