from __future__ import annotations

import json

import pytest

from skein.tools import ToolContext, build_registry, validate_input
from skein.tools.shell import is_read_only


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
        "todo", "ask_user", "run_shell", "process", "read_file", "write_file", "edit_file", "list_files",
        "search_files", "memory", "skill_view", "skill_manage", "delegate", "schedule", "recall",
    ]
    # Groups switched off in Settings leave their tools out.
    names = [d["name"] for d in build_registry(memory, skills, ["shell", "team", "recall"]).definitions()]
    assert "run_shell" not in names and "delegate" not in names and "recall" not in names
    assert "read_file" in names and "schedule" in names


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


# ---- live output, stopping, undo copies -------------------------------------------

def test_shell_streams_lines_as_they_come(memory, skills, config, workdir):
    import sys

    seen = []
    ctx = ToolContext(config=config, cwd=workdir, approve=lambda _d: True, progress=seen.append)
    cmd = f'"{sys.executable}" -c "import time\nfor i in range(3): print(\'line\', i, flush=True); time.sleep(0.05)"'
    out, err = registry(memory, skills).run("run_shell", {"command": cmd}, ctx)
    assert not err and "line 2" in out
    assert "".join(seen).count("line") == 3


def test_shell_stops_when_cancelled(memory, skills, config, workdir):
    import time

    start = time.time()
    ctx = ToolContext(config=config, cwd=workdir, approve=lambda _d: True,
                      cancelled=lambda: time.time() - start > 0.3)
    with pytest.raises(KeyboardInterrupt):
        registry(memory, skills).run("run_shell", {"command": "sleep 20"}, ctx)
    assert time.time() - start < 5


def test_file_tools_keep_a_copy_first(memory, skills, config, workdir):
    seen = []
    ctx = ToolContext(config=config, cwd=workdir, approve=lambda _d: True, checkpoint=seen.append)
    reg = registry(memory, skills)
    reg.run("write_file", {"path": "a.txt", "content": "one\n"}, ctx)
    reg.run("edit_file", {"path": "a.txt", "old_text": "one", "new_text": "two"}, ctx)
    assert [p.name for p in seen] == ["a.txt", "a.txt"]


def test_checkpoints_undo_an_edit(tmp_path):
    from skein.checkpoints import Changed, Checkpoints, RevertError

    cp = Checkpoints(tmp_path / "home", "s1")
    f = tmp_path / "notes.txt"
    f.write_text("before\n")
    cp.before("t1", f)
    f.write_text("after\n")
    assert cp.after("t1", ok=True) is True
    assert cp.states() == {"t1": "ready"}
    assert cp.revert("t1") == str(f) and f.read_text() == "before\n"
    assert cp.states() == {"t1": "reverted"}
    with pytest.raises(RevertError):
        cp.revert("t1")

    # a file that changed again needs force
    cp.before("t2", f)
    f.write_text("skein's\n")
    cp.after("t2", ok=True)
    f.write_text("the user's\n")
    with pytest.raises(Changed):
        cp.revert("t2")
    cp.revert("t2", force=True)
    assert f.read_text() == "before\n"


def test_checkpoints_new_files_and_no_ops(tmp_path):
    from skein.checkpoints import Checkpoints, RevertError

    cp = Checkpoints(tmp_path / "home", "s1")
    new = tmp_path / "new.txt"
    cp.before("t1", new)
    new.write_text("made\n")
    assert cp.after("t1", ok=True)
    cp.revert("t1")
    assert not new.exists()  # undoing a new file removes it

    same = tmp_path / "same.txt"
    same.write_text("x")
    cp.before("t2", same)
    assert cp.after("t2", ok=True) is False  # nothing changed: nothing to undo
    cp.before("t3", same)
    same.write_text("y")
    assert cp.after("t3", ok=False) is False  # the step failed
    assert cp.get("t2") is None and cp.get("t3") is None
    with pytest.raises(RevertError):
        cp.revert("../../etc")
    cp.delete_all()
    assert not cp.dir.exists()


# ---- the rename from aqua --------------------------------------------------------

def test_old_aqua_folder_is_moved(tmp_path, monkeypatch):
    from skein.config import Config, skein_home

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in ("SKEIN_HOME", "AQUA_HOME", "SKEIN_MODEL", "AQUA_MODEL", "SKEIN_PROVIDER", "AQUA_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    old = tmp_path / ".aqua"
    (old / "memories").mkdir(parents=True)
    (old / "memories" / "USER.md").write_text("Likes tea.")
    (old / "config.json").write_text('{"provider": "ollama", "ollama_model": "qwen3:4b"}')

    assert skein_home() == tmp_path / ".skein"
    assert not old.exists()
    assert (tmp_path / ".skein" / "memories" / "USER.md").read_text() == "Likes tea."
    assert Config.load().active_model == "qwen3:4b"
    # a later .aqua (an old copy that ran again) never overwrites the new folder
    old.mkdir()
    assert skein_home() == tmp_path / ".skein" and old.exists()


def test_old_environment_variables_still_work(tmp_path, monkeypatch):
    from skein.config import Config, skein_home

    monkeypatch.delenv("SKEIN_HOME", raising=False)
    monkeypatch.setenv("AQUA_HOME", str(tmp_path / "custom"))
    assert skein_home() == tmp_path / "custom"
    monkeypatch.setenv("SKEIN_HOME", str(tmp_path / "newer"))
    assert skein_home() == tmp_path / "newer"  # the new name wins
    monkeypatch.delenv("SKEIN_PROVIDER", raising=False)
    monkeypatch.delenv("SKEIN_MODEL", raising=False)
    monkeypatch.setenv("AQUA_PROVIDER", "ollama")
    monkeypatch.setenv("AQUA_MODEL", "qwen3:14b")
    cfg = Config.load()
    assert cfg.provider == "ollama" and cfg.active_model == "qwen3:14b"
