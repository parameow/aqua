from __future__ import annotations

from pathlib import Path

import pytest
from anthropic.types.beta import BetaMessage

from skein.config import Config
from skein.memory import MemoryStore
from skein.skills import SkillStore
from skein.tools import ToolContext


@pytest.fixture
def config(tmp_path, monkeypatch) -> Config:
    monkeypatch.setenv("SKEIN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SKEIN_MODEL", raising=False)
    cfg = Config.load()
    cfg.ensure_dirs()
    # Background reviews would use up the scripted replies of fake models; tests switch them on.
    cfg.learning_reviews = False
    return cfg


@pytest.fixture
def workdir(tmp_path) -> Path:
    d = tmp_path / "work"
    d.mkdir()
    return d


@pytest.fixture
def ctx(config, workdir) -> ToolContext:
    return ToolContext(config=config, cwd=workdir, approve=lambda _d: True)


@pytest.fixture
def memory(config) -> MemoryStore:
    return MemoryStore(config)


@pytest.fixture
def skills(config) -> SkillStore:
    return SkillStore(config)


def make_message(content: list[dict], stop_reason: str = "end_turn", **extra) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
            **extra,
        }
    )


class Event:
    def __init__(self, type: str, **kw):
        self.type = type
        self.__dict__.update(kw)


class FakeStream:
    def __init__(self, message: BetaMessage):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for block in self.message.content:
            if block.type == "text":
                yield Event("text", text=block.text)
            yield Event("content_block_stop", content_block=block)

    def get_final_message(self):
        return self.message


class FakeClient:
    """Plays back scripted responses and records every request."""

    def __init__(self, responses: list):
        self.responses = list(responses)
        self.requests: list[dict] = []
        outer = self

        class _Messages:
            def stream(self, **params):
                # Snapshot messages: the agent keeps appending to the same list.
                outer.requests.append({**params, "messages": [dict(m) for m in params["messages"]]})
                item = outer.responses.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return FakeStream(item)

        class _Beta:
            messages = _Messages()

        self.beta = _Beta()


class RecordingUI:
    def __init__(self, approve: bool = True):
        self.events: list[tuple] = []
        self._approve = approve

    def text(self, delta):
        self.events.append(("text", delta))

    def thinking(self, delta):
        self.events.append(("thinking", delta))

    def block_end(self):
        pass

    def tool_call(self, name, args):
        self.events.append(("tool_call", name, args))

    def tool_result(self, name, output, is_error):
        self.events.append(("tool_result", name, output, is_error))

    def server_tool(self, name, args):
        self.events.append(("server_tool", name, args))

    def notice(self, message):
        self.events.append(("notice", message))

    def approve(self, description):
        self.events.append(("approve", description))
        return self._approve
