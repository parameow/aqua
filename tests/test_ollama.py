from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from skein.agent import Agent
from skein.ollama import (
    OllamaBackend,
    OllamaError,
    normalize_host,
    to_ollama_messages,
    tool_definitions,
    visible_text,
)

from .conftest import RecordingUI


class FakeOllama:
    """A tiny HTTP server speaking Ollama's streaming /api/chat."""

    def __init__(self, replies: list, status: int = 200):
        self.replies = list(replies)
        self.requests: list[dict] = []
        self.status = status
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                if outer.status != 200:
                    data = json.dumps({"error": f"model '{body['model']}' not found"}).encode()
                    self.send_response(outer.status)
                else:
                    chunks = outer.replies.pop(0)
                    data = "".join(json.dumps(c) + "\n" for c in chunks).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def chunk(content="", tool_calls=None, done=False, **extra):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"model": "qwen3:8b", "message": msg, "done": done, **extra}


def final(reason="stop"):
    return chunk(done=True, done_reason=reason, prompt_eval_count=50, eval_count=7)


@pytest.fixture
def ollama_config(config):
    config.provider = "ollama"
    return config


def test_normalize_host():
    assert normalize_host("http://localhost:11434") == "http://localhost:11434"
    assert normalize_host("0.0.0.0") == "http://127.0.0.1:11434"
    assert normalize_host("myhost:9000") == "http://myhost:9000"


def test_visible_text_hides_reasoning():
    assert visible_text("<think>hmm</think>\nHello") == "Hello"
    assert visible_text("Hi <think>still going") == "Hi "
    assert visible_text("Hi <thi") == "Hi "
    assert visible_text("plain") == "plain"


def test_tool_definitions_skip_server_tools():
    defs = tool_definitions([
        {"name": "run_shell", "description": "d", "input_schema": {"type": "object"}, "eager_input_streaming": True},
        {"type": "web_search_20260318", "name": "web_search"},
    ])
    assert defs == [{"type": "function", "function": {"name": "run_shell", "description": "d",
                                                     "parameters": {"type": "object"}}}]


def test_history_translation():
    history = [
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "x"},
            {"type": "text", "text": "Sure."},
            {"type": "tool_use", "id": "toolu_1", "name": "run_shell", "input": {"command": "ls"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "content": "a.txt", "is_error": False},
        ]},
        {"role": "assistant", "content": [{"type": "text", "text": "One file."}]},
    ]
    assert to_ollama_messages("SYS", history) == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "list files"},
        {"role": "assistant", "content": "Sure.",
         "tool_calls": [{"function": {"name": "run_shell", "arguments": {"command": "ls"}}}]},
        {"role": "tool", "content": "a.txt", "tool_name": "run_shell"},
        {"role": "assistant", "content": "One file."},
    ]


def test_agent_loop_with_ollama(ollama_config, workdir):
    (workdir / "hello.txt").write_text("hi there")
    server = FakeOllama([
        [chunk("<think>I should read it</think>"), chunk("Reading."),
         chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": "hello.txt"}}}]),
         final()],
        [chunk("It says "), chunk("hi there."), final()],
    ])
    try:
        ollama_config.ollama_host = server.url
        ui = RecordingUI()
        agent = Agent(ollama_config, None, ui, cwd=workdir)
        assert agent.run("what's in hello.txt") == "It says hi there."
    finally:
        server.close()

    first, second = server.requests
    assert first["model"] == "qwen3:8b" and first["stream"] is True
    assert first["options"] == {"num_ctx": 16384}
    names = [t["function"]["name"] for t in first["tools"]]
    assert "read_file" in names and "web_search" not in names
    assert "search the web" not in first["messages"][0]["content"]
    # the tool result went back as a tool message
    assert second["messages"][-1]["role"] == "tool"
    assert "hi there" in second["messages"][-1]["content"]
    assert second["messages"][-1]["tool_name"] == "read_file"
    # reasoning was hidden from the user and from history
    shown = "".join(e[1] for e in ui.events if e[0] == "text")
    assert "think" not in shown and "Reading." in shown
    assert agent.session.messages[1]["content"][0] == {"type": "text", "text": "Reading."}
    assert agent.usage["input"] == 100


def test_string_arguments_are_parsed(ollama_config):
    server = FakeOllama([[chunk(tool_calls=[{"function": {"name": "run_shell",
                                                           "arguments": "{\"command\": \"ls\"}"}}]), final()]])
    try:
        ollama_config.ollama_host = server.url
        resp = OllamaBackend(ollama_config).stream("s", [{"role": "user", "content": "x"}], [], RecordingUI(), False)
    finally:
        server.close()
    assert resp.stop_reason == "tool_use"
    assert resp.content[0].input == {"command": "ls"}


def test_missing_model_message(ollama_config):
    server = FakeOllama([], status=404)
    try:
        ollama_config.ollama_host = server.url
        with pytest.raises(OllamaError, match="ollama pull qwen3:8b"):
            OllamaBackend(ollama_config).stream("s", [{"role": "user", "content": "x"}], [], RecordingUI(), False)
    finally:
        server.close()


def test_ollama_not_running(ollama_config):
    ollama_config.ollama_host = "http://127.0.0.1:1"
    with pytest.raises(OllamaError, match="Make sure Ollama is running"):
        OllamaBackend(ollama_config, timeout=5).stream("s", [], [], RecordingUI(), False)
