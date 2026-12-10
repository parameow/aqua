from __future__ import annotations

import json
import os
import stat
import sys
import textwrap
import threading
import time

import pytest

from skein import team
from skein.prompt import build_system_prompt
from skein.tools import ToolContext, build_registry

# A stand-in for each helper's CLI. It logs how it was called, then answers the
# way the real tool does: JSON on stdout (claude, gemini), the -o file (codex),
# or one JSON answer (antigravity).
FAKE = textwrap.dedent(
    """\
    #!{python}
    import json, os, re, sys, time
    kind = {kind!r}
    args = sys.argv[1:]
    stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({{"kind": kind, "args": args, "stdin": stdin, "cwd": os.getcwd()}}) + "\\n")
    behaviour = os.environ.get("FAKE_BEHAVIOUR", "ok")
    time.sleep(float(os.environ.get("FAKE_DELAY", "0")))
    if behaviour == "sleep":
        time.sleep(60)
    if behaviour == "auth":
        print("Error: please log in first", file=sys.stderr)
        sys.exit(1)
    prompt = args[-1] if args and args[-1] not in ("-",) and not args[-1].startswith("-") else stdin
    if kind == "claude":
        print(json.dumps({{"type": "system", "subtype": "init"}}))
        print(json.dumps({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "name": "Bash", "input": {{"command": "ls -la"}}}}]}}}}), flush=True)
        print(json.dumps({{"type": "result", "is_error": False, "result": "claude says hi"}}))
    elif kind == "codex":
        out = args[args.index("-o") + 1]
        print("progress noise")
        open(out, "w").write("codex did it")
    elif kind == "gemini":
        if behaviour == "error":
            print(json.dumps({{"error": {{"message": "quota exceeded"}}}}))
            sys.exit(1)
        print(json.dumps({{"response": "gemini says hi", "stats": {{}}}}))
    elif kind == "agy":
        task = args[args.index("-p") + 1]
        found = re.search(r"in this file. Read it and do what it says: (.+)$", task)
        if found:
            task = open(found.group(1)).read()
        if behaviour == "error":
            print(json.dumps({{"status": "ERROR", "error": {{"message": "model not found"}}, "response": ""}}))
            sys.exit(3)
        if behaviour == "cut":
            print(json.dumps({{"status": "SUCCESS", "finished_reason": "print_timeout", "response": "half done"}}))
            sys.exit(3)
        print(json.dumps({{"status": "SUCCESS", "response": "antigravity answer: " + task[:20],
                          "denied_actions": [{{"action": "command(rm -rf build)"}}] if behaviour == "denied" else []}},
                         indent=2), flush=True)
        if behaviour == "linger":
            time.sleep(60)
    """
)


@pytest.fixture
def fakes(config, tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    keys = {"claude": "claude", "chatgpt": "codex", "gemini": "gemini", "antigravity": "agy"}
    for key, kind in keys.items():
        path = bindir / kind
        path.write_text(FAKE.format(python=sys.executable, kind=kind))
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        config.team[key] = {"command": str(path)}

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return calls


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake CLIs are POSIX scripts")


def test_claude_look(config, workdir, fakes):
    out = team.run("claude", "What is in this folder?", "look", str(workdir), config)
    assert out.startswith("Claude finished") and out.endswith("claude says hi")
    (call,) = fakes()
    args = call["args"]
    assert args[:4] == ["-p", "--output-format", "stream-json", "--verbose"]
    assert args[args.index("--permission-mode") + 1] == "plan"
    assert "What is in this folder?" in args[-1] and team.LOOK_RULE in args[-1]
    assert os.path.samefile(call["cwd"], workdir)


def test_codex_work(config, workdir, fakes):
    out = team.run("chatgpt", "Make a README", "work", str(workdir), config)
    assert out.endswith("codex did it")
    args = fakes()[0]["args"]
    assert args[0] == "exec" and "--skip-git-repo-check" in args
    assert args[args.index("-s") + 1] == "workspace-write"
    assert args[args.index("-C") + 1] == str(workdir)
    assert args[-1] == "Make a README"  # no read-only rule in work mode


def test_long_task_goes_through_stdin(config, workdir, fakes):
    task = "x" * (team.MAX_ARG_PROMPT + 10)
    team.run("chatgpt", task, "work", str(workdir), config)
    call = fakes()[0]
    assert call["args"][-1] == "-" and call["stdin"] == task


def test_gemini_answer_and_error(config, workdir, fakes, monkeypatch):
    out = team.run("gemini", "Summarise", "look", str(workdir), config)
    assert out.endswith("gemini says hi")
    args = fakes()[0]["args"]
    assert args[args.index("--approval-mode") + 1] == "plan"
    monkeypatch.setenv("FAKE_BEHAVIOUR", "error")
    with pytest.raises(team.HelperError, match="quota exceeded"):
        team.run("gemini", "Summarise", "look", str(workdir), config)


def test_antigravity_json_answer(config, workdir, fakes):
    out = team.run("antigravity", "Build it", "work", str(workdir), config)
    assert out.endswith("antigravity answer: Build it")
    call = fakes()[0]
    assert "--dangerously-skip-permissions" in call["args"]
    assert call["args"][call["args"].index("--output-format") + 1] == "json"
    assert call["cwd"] == str(workdir) and call["stdin"] == ""
    out = team.run("antigravity", "Look around", "look", str(workdir), config)
    args = fakes()[1]["args"]
    assert args[args.index("--mode") + 1] == "plan" and "--dangerously-skip-permissions" not in args


def test_antigravity_long_task_goes_in_a_file(config, workdir, fakes):
    task = "Make it " + "really " * 2000 + "good"
    out = team.run("antigravity", task, "work", str(workdir), config)
    assert "antigravity answer: Make it really" in out
    args = fakes()[0]["args"]
    assert task not in " ".join(args) and "--add-dir" in args


@pytest.mark.parametrize("behaviour, expected", [
    ("error", "model not found"),
    ("cut", "ran out of time.*half done"),
])
def test_antigravity_failures(config, workdir, fakes, monkeypatch, behaviour, expected):
    monkeypatch.setenv("FAKE_BEHAVIOUR", behaviour)
    with pytest.raises(team.HelperError, match=f"(?s){expected}"):
        team.run("antigravity", "Build it", "work", str(workdir), config)


def test_antigravity_says_what_it_was_not_allowed_to_do(config, workdir, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_BEHAVIOUR", "denied")
    out = team.run("antigravity", "Clean up", "look", str(workdir), config)
    assert "wasn't allowed to: command(rm -rf build)" in out


def test_antigravity_stopped_when_it_hangs_after_answering(config, workdir, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_BEHAVIOUR", "linger")
    monkeypatch.setattr(team, "AFTER_ANSWER_GRACE", 1.0)
    started = time.monotonic()
    out = team.run("antigravity", "Build it", "work", str(workdir), config)
    assert out.endswith("antigravity answer: Build it") and time.monotonic() - started < 15


def test_sign_in_hint(config, workdir, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_BEHAVIOUR", "auth")
    with pytest.raises(team.HelperError, match="Sign in"):
        team.run("claude", "hi", "look", str(workdir), config)


def test_not_installed(config, workdir, monkeypatch):
    monkeypatch.setattr(team, "find_executable", lambda h, c: None)
    with pytest.raises(team.HelperError, match="Team panel"):
        team.run("claude", "hi", "look", str(workdir), config)


def test_timeout_kills_helper(config, workdir, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_BEHAVIOUR", "sleep")
    config.team_timeout = 1
    start = time.monotonic()
    with pytest.raises(team.HelperError, match="didn't finish"):
        team.run("claude", "hi", "look", str(workdir), config)
    assert time.monotonic() - start < 15


def test_stop_button(config, workdir, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_BEHAVIOUR", "sleep")
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    start = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        team.run("claude", "hi", "look", str(workdir), config, cancelled=stop.is_set)
    assert time.monotonic() - start < 15


def test_delegate_tool_approvals(config, workdir, fakes, memory, skills):
    registry = build_registry(memory, skills)
    asked = []

    def approve(desc):
        asked.append(desc)
        return True

    ctx = ToolContext(config=config, cwd=workdir, approve=approve)
    out, err = registry.run("delegate", {"helper": "claude", "task": "look around"}, ctx)
    assert not err and "claude says hi" in out and asked == []  # read-only: no prompt
    out, err = registry.run("delegate", {"helper": "claude", "task": "fix it", "mode": "work"}, ctx)
    assert not err and "can change files" in asked[-1]
    registry.run("delegate", {"helper": "antigravity", "task": "look", "mode": "look"}, ctx)
    assert "can't be locked to read-only" in asked[-1]

    ctx = ToolContext(config=config, cwd=workdir, approve=lambda d: False)
    out, err = registry.run("delegate", {"helper": "chatgpt", "task": "x", "mode": "work"}, ctx)
    assert err and "declined" in out
    out, err = registry.run("delegate", {"helper": "nobody", "task": "x"}, ctx)
    assert err  # rejected by the schema's enum


def test_prompt_lists_installed_helpers(config, workdir, fakes, memory, skills, monkeypatch):
    real = team.find_executable
    monkeypatch.setattr(team, "find_executable", lambda h, c: None if h.key == "gemini" else real(h, c))
    section = team.prompt_section(config)
    assert "- claude: Claude by Anthropic" in section
    assert "- antigravity:" in section and "experimental" not in section
    assert "Not installed: Gemini." in section
    prompt = build_system_prompt(memory, skills, workdir, team_section=section)
    assert prompt.endswith(section)


def test_prompt_when_nobody_installed(config, monkeypatch):
    monkeypatch.setattr(team, "find_executable", lambda h, c: None)
    assert "No helper agents are installed" in team.prompt_section(config)


def test_progress_lines():
    claude, gemini, codex = team.HELPERS["claude"], team.HELPERS["gemini"], team.HELPERS["chatgpt"]
    event = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "notes.txt"}},
        {"type": "text", "text": "Looks fine.\nMore detail"}]}}
    assert team.progress_line(claude, json.dumps(event)) == "▸ Read notes.txt\nLooks fine."
    assert team.progress_line(claude, json.dumps({"type": "result", "result": "x"})) == ""
    assert team.progress_line(claude, "{not json") == ""
    assert team.progress_line(gemini, '{"response": "hi"}') == ""
    assert team.progress_line(codex, "\x1b[32mworking\x1b[0m  ") == "working"
    assert team.progress_line(codex, "   ") == ""


def test_helper_progress_is_reported(config, workdir, fakes):
    seen = []
    out = team.run("claude", "look around", "look", str(workdir), config, progress=seen.append)
    assert out.endswith("claude says hi")
    assert "▸ Bash ls -la" in "\n".join(seen)


def test_helpers_asked_in_one_reply_run_side_by_side(config, workdir, fakes, monkeypatch):
    """Two helpers that take a second each finish in about a second together, and one the user
    declines is reported without holding up the others."""
    from skein.agent import Agent

    from .conftest import FakeClient, RecordingUI, make_message

    monkeypatch.setenv("FAKE_DELAY", "1.5")
    calls = [
        {"type": "tool_use", "id": "t1", "name": "delegate", "input": {"helper": "claude", "task": "review a"}},
        {"type": "tool_use", "id": "t2", "name": "delegate", "input": {"helper": "chatgpt", "task": "review b"}},
        {"type": "tool_use", "id": "t3", "name": "delegate",
         "input": {"helper": "gemini", "task": "change c", "mode": "work"}},
    ]
    client = FakeClient([make_message(calls, "tool_use"), make_message([{"type": "text", "text": "Both done."}])])

    class UI(RecordingUI):
        def approve(self, description):
            super().approve(description)
            return "Gemini" not in description  # say no to the one that changes files

    ui = UI()
    agent = Agent(config, client, ui, cwd=workdir)
    started = time.monotonic()
    assert agent.run("have them review") == "Both done."
    assert time.monotonic() - started < 2 * 1.5  # side by side, not one after another
    results = agent.session.messages[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2", "t3"]  # in the order asked
    by_id = {r["tool_use_id"]: r for r in results}
    assert "claude says hi" in by_id["t1"]["content"] and not by_id["t1"]["is_error"]
    assert "codex did it" in by_id["t2"]["content"] and not by_id["t2"]["is_error"]
    assert by_id["t3"]["is_error"] and "declined" in by_id["t3"]["content"]
    assert len([c for c in fakes() if c["kind"] in ("claude", "codex")]) == 2
    assert not [c for c in fakes() if c["kind"] == "gemini"]
    # Every card was opened and closed.
    assert [e[0] for e in ui.events if e[0] in ("tool_call", "tool_result")].count("tool_result") == 3
    assert set(agent.session.tool_times) >= {"t1", "t2"}
