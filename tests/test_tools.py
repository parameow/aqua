from __future__ import annotations

import json

from aqua.tools import ToolContext, build_registry, validate_input
from aqua.tools.shell import is_read_only


def registry(memory, skills):
    return build_registry(memory, skills)


def test_validate_input():
    schema = {
        "type": "object",
        "properties": {"a": {"type": "string"}, "n": {"type": "integer"}, "e": {"type": "string", "enum": ["x"]}},
        "required": ["a"],
    }
    assert validate_input(schema, {"a": "hi", "n": 2}) is None
    assert "missing" in validate_input(schema, {"n": 2})
    assert "must be integer" in validate_input(schema, {"a": "hi", "n": "2"})
    assert "must be integer" in validate_input(schema, {"a": "hi", "n": True})
    assert "one of" in validate_input(schema, {"a": "hi", "e": "y"})
    assert validate_input(schema, "nope") == "input must be a JSON object"


def test_invalid_input_is_reported_not_run(memory, skills, ctx):
    out, err = registry(memory, skills).run("write_file", {"path": "x.txt"}, ctx)
    assert err
    assert "INVALID_JSON" in json.loads(out)
    assert not (ctx.cwd / "x.txt").exists()


def test_tool_definitions_stream_inputs(memory, skills):
    defs = registry(memory, skills).definitions()
    assert all(d["eager_input_streaming"] is True for d in defs)
    assert [d["name"] for d in defs] == [
        "run_shell", "read_file", "write_file", "edit_file", "list_files", "search_files",
        "memory", "skill_view", "skill_manage", "delegate",
    ]


def test_is_read_only():
    assert is_read_only("ls -la")
    assert is_read_only("git status")
    assert is_read_only("grep -rn foo .")
    assert not is_read_only("rm -rf /")
    assert not is_read_only("ls; rm x")
    assert not is_read_only("cat a > b")
    assert not is_read_only("echo $(whoami)")
    assert not is_read_only("git push")
    assert not is_read_only("find . -delete")
    assert not is_read_only("")


def test_shell_runs_and_reports_exit_code(memory, skills, ctx):
    out, err = registry(memory, skills).run("run_shell", {"command": "echo hello && exit 3"}, ctx)
    assert not err
    assert "hello" in out and "[exit code 3]" in out


def test_shell_asks_for_approval_and_respects_decline(memory, skills, config, workdir):
    asked = []
    ctx = ToolContext(config=config, cwd=workdir, approve=lambda d: asked.append(d) or False)
    out, err = registry(memory, skills).run("run_shell", {"command": "touch made.txt"}, ctx)
    assert err and "declined" in out
    assert asked and "touch made.txt" in asked[0]
    assert not (workdir / "made.txt").exists()
    # read-only commands don't ask
    asked.clear()
    registry(memory, skills).run("run_shell", {"command": "ls"}, ctx)
    assert asked == []


def test_shell_timeout(memory, skills, ctx):
    out, err = registry(memory, skills).run("run_shell", {"command": "sleep 5", "timeout": 1}, ctx)
    assert err and "timed out" in out


def test_write_read_edit(memory, skills, ctx):
    reg = registry(memory, skills)
    out, err = reg.run("write_file", {"path": "sub/a.txt", "content": "one\ntwo\nthree\n"}, ctx)
    assert not err
    out, err = reg.run("read_file", {"path": "sub/a.txt", "offset": 2, "limit": 1}, ctx)
    assert not err and "2\ttwo" in out and "three" not in out
    out, err = reg.run("edit_file", {"path": "sub/a.txt", "old_text": "two", "new_text": "2"}, ctx)
    assert not err
    assert (ctx.cwd / "sub/a.txt").read_text() == "one\n2\nthree\n"
    out, err = reg.run("edit_file", {"path": "sub/a.txt", "old_text": "missing", "new_text": "x"}, ctx)
    assert err and "not found" in out


def test_edit_requires_unique_match(memory, skills, ctx):
    (ctx.cwd / "b.txt").write_text("x x x")
    reg = registry(memory, skills)
    out, err = reg.run("edit_file", {"path": "b.txt", "old_text": "x", "new_text": "y"}, ctx)
    assert err and "3 times" in out
    out, err = reg.run("edit_file", {"path": "b.txt", "old_text": "x", "new_text": "y", "replace_all": True}, ctx)
    assert not err and (ctx.cwd / "b.txt").read_text() == "y y y"


def test_list_and_search(memory, skills, ctx):
    (ctx.cwd / "pkg").mkdir()
    (ctx.cwd / "pkg" / "m.py").write_text("def hello():\n    return 1\n")
    (ctx.cwd / "notes.md").write_text("Hello world\n")
    (ctx.cwd / ".git").mkdir()
    (ctx.cwd / ".git" / "config").write_text("hello")
    reg = registry(memory, skills)
    out, _ = reg.run("list_files", {"pattern": "*.py"}, ctx)
    assert "pkg/m.py" in out and "notes.md" not in out
    out, _ = reg.run("list_files", {}, ctx)
    assert ".git" not in out
    out, _ = reg.run("search_files", {"regex": "hello"}, ctx)
    assert "pkg/m.py:1:" in out and "notes.md:1:" in out and ".git" not in out
    out, _ = reg.run("search_files", {"regex": "hello", "case_sensitive": True, "glob": "*.md"}, ctx)
    assert out == "No matches."


def test_long_output_is_truncated(memory, skills, ctx):
    ctx.config.max_tool_output = 100
    (ctx.cwd / "big.txt").write_text("y\n" * 1000)
    out, err = registry(memory, skills).run("read_file", {"path": "big.txt"}, ctx)
    assert not err and "truncated" in out and len(out) < 200
