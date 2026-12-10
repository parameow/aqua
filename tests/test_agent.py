from __future__ import annotations

import json

import pytest

from skein.agent import COMPACTION_BETA, FALLBACK_BETA, Agent
from skein.session import Session

from .conftest import FakeClient, RecordingUI, make_message


def tool_use(id, name, input):
    return {"type": "tool_use", "id": id, "name": name, "input": input}


def text(t):
    return {"type": "text", "text": t}


def test_tool_loop_runs_tool_and_returns_answer(config, workdir):
    client = FakeClient([
        make_message([text("Checking."), tool_use("toolu_1", "run_shell", {"command": "echo hi"})], "tool_use"),
        make_message([text("It printed hi.")]),
    ])
    ui = RecordingUI()
    agent = Agent(config, client, ui, cwd=workdir)
    assert agent.run("run echo hi") == "It printed hi."

    msgs = agent.session.messages
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    result = msgs[2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1"
    assert "hi" in result["content"] and result["is_error"] is False
    # assistant turns are stored as plain dicts the API accepts back
    assert msgs[1]["content"][1] == tool_use("toolu_1", "run_shell", {"command": "echo hi"})
    assert ("tool_call", "run_shell", {"command": "echo hi"}) in ui.events
    # the second request carried the tool result
    assert client.requests[1]["messages"][-1]["content"][0]["tool_use_id"] == "toolu_1"


def test_request_params(config, workdir):
    client = FakeClient([make_message([text("hello")])])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)
    agent.run("hi")
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"] == {"effort": "high"}
    assert req["cache_control"] == {"type": "ephemeral"}
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert req["fallbacks"] == "default"
    assert set(req["betas"]) == {FALLBACK_BETA, COMPACTION_BETA}
    assert req["context_management"] == {"edits": [{"type": "compact_20260112"}]}
    names = [t["name"] for t in req["tools"]]
    assert "web_search" in names and "run_shell" in names
    assert "container" not in req


def test_system_prompt_frozen_within_session(config, workdir):
    client = FakeClient([
        make_message([tool_use("toolu_1", "memory", {"action": "add", "target": "user", "content": "Name is Sam"})], "tool_use"),
        make_message([text("Noted.")]),
        make_message([text("Hi Sam.")]),
    ])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)
    agent.run("I'm Sam")
    agent.run("hello")
    systems = {r["system"][0]["text"] for r in client.requests}
    assert len(systems) == 1  # memory write didn't change the prompt mid-session
    assert "Name is Sam" not in systems.pop()
    # ...but a new session sees it
    fresh = Agent(config, FakeClient([]), RecordingUI(), cwd=workdir)
    assert "Name is Sam" in fresh.session.system


def test_declined_tool_reports_error(config, workdir):
    client = FakeClient([
        make_message([tool_use("toolu_1", "write_file", {"path": "a.txt", "content": "x"})], "tool_use"),
        make_message([text("OK, I won't.")]),
    ])
    ui = RecordingUI(approve=False)
    agent = Agent(config, client, ui, cwd=workdir)
    agent.run("make a file")
    result = agent.session.messages[2]["content"][0]
    assert result["is_error"] and "declined" in result["content"]
    assert not (workdir / "a.txt").exists()


def test_auto_approvals_skip_prompt(config, workdir):
    config.approvals = "auto"
    client = FakeClient([
        make_message([tool_use("toolu_1", "write_file", {"path": "a.txt", "content": "x"})], "tool_use"),
        make_message([text("Done.")]),
    ])
    ui = RecordingUI(approve=False)
    Agent(config, client, ui, cwd=workdir).run("make a file")
    assert (workdir / "a.txt").read_text() == "x"
    assert not any(e[0] == "approve" for e in ui.events)


def test_truncated_tool_input_is_not_run(config, workdir):
    config.approvals = "auto"
    client = FakeClient([
        make_message([tool_use("toolu_1", "write_file", {"path": "a.txt", "content": "par"})], "max_tokens"),
        make_message([text("Retrying in pieces.")]),
    ])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)
    agent.run("write a big file")
    assert not (workdir / "a.txt").exists()
    result = agent.session.messages[2]["content"][0]
    assert result["is_error"] and "cut off" in result["content"]


def test_refusal_is_not_added_to_history(config, workdir):
    client = FakeClient([
        make_message([], "refusal", stop_details={"type": "refusal", "category": None, "explanation": "policy"}),
    ])
    ui = RecordingUI()
    agent = Agent(config, client, ui, cwd=workdir)
    assert agent.run("something") == ""
    assert [m["role"] for m in agent.session.messages] == ["user"]
    assert any(e[0] == "notice" and "declined" in e[1] for e in ui.events)


def test_pause_turn_is_resent_and_container_kept(config, workdir):
    server_use = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "x"}}
    client = FakeClient([
        make_message([server_use], "pause_turn", container={"id": "cntr_1", "expires_at": "2026-12-10T00:00:00Z"}),
        make_message([text("Found it.")]),
    ])
    ui = RecordingUI()
    agent = Agent(config, client, ui, cwd=workdir)
    assert agent.run("search x") == "Found it."
    second = client.requests[1]
    assert second["container"] == "cntr_1"
    assert second["messages"][-1]["role"] == "assistant"  # paused turn sent back unchanged
    assert ("server_tool", "web_search", {"query": "x"}) in ui.events


def test_malformed_stream_is_retried(config, workdir):
    client = FakeClient([ValueError("bad json"), make_message([text("ok")])])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)
    assert agent.run("hi") == "ok"
    assert len(client.requests) == 2


def test_interrupt_during_tools_keeps_history_valid(config, workdir, monkeypatch):
    client = FakeClient([
        make_message([
            tool_use("toolu_1", "read_file", {"path": "x"}),
            tool_use("toolu_2", "read_file", {"path": "y"}),
        ], "tool_use"),
    ])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(agent.registry, "run", boom)
    with pytest.raises(KeyboardInterrupt):
        agent.run("read things")
    last = agent.session.messages[-1]
    assert last["role"] == "user"
    assert {r["tool_use_id"] for r in last["content"]} == {"toolu_1", "toolu_2"}


def test_session_round_trip(config, workdir):
    client = FakeClient([make_message([text("hello")])])
    agent = Agent(config, client, RecordingUI(), cwd=workdir)
    agent.run("hi there")
    sid = agent.session.id
    assert Session.list_ids(config) == [sid]
    loaded = Session.load(config, sid)
    assert loaded.messages == agent.session.messages
    assert loaded.system == agent.session.system
    assert loaded.title == "hi there"
    json.dumps(loaded.messages)  # plain JSON

    client2 = FakeClient([make_message([text("welcome back")])])
    resumed = Agent(config, client2, RecordingUI(), cwd=workdir, session=loaded)
    resumed.run("again")
    assert client2.requests[0]["system"][0]["text"] == agent.session.system
    assert len(client2.requests[0]["messages"]) == 3
