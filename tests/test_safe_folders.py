"""Safe folders: file tools stay inside them; commands and helpers that reach outside ask first."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from skein.prompt import build_system_prompt
from skein.tools import ToolContext, build_registry, safe_folders
from skein.tools.danger import is_danger

from .test_phone import _pair, _phone_client, phones_web  # noqa: F401 - phones_web is a fixture
from .test_web import running_app, WRITE_NOTES

WINDOWS = sys.platform == "win32"


@pytest.fixture
def places(tmp_path, config):
    safe = tmp_path / "safe"
    safe.mkdir()
    (safe / "notes.txt").write_text("hello\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("private\n")
    config.safe_folders = [str(safe)]
    return safe, outside


def _ctx(config, cwd, asked=None, answer=True):
    def approve(desc):
        if asked is not None:
            asked.append(desc)
        return answer
    return ToolContext(config=config, cwd=cwd, approve=approve)


def _junction(link: Path, target: Path) -> None:
    """A Windows junction (needs no special rights), or a symlink elsewhere."""
    try:
        if WINDOWS:
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, AttributeError, ImportError) as e:
        pytest.skip(f"can't make a link here: {e}")


# --- the path check ------------------------------------------------------------

def test_no_safe_folders_means_no_limit(config, places, memory, skills):
    safe, outside = places
    config.safe_folders = []
    reg = build_registry(memory, skills)
    out, err = reg.run("read_file", {"path": str(outside / "secret.txt")}, _ctx(config, safe))
    assert not err and "private" in out
    assert safe_folders.allowed(outside, config)
    assert safe_folders.outside(f"cat {outside / 'secret.txt'}", str(outside), config) == []


def test_inside_and_outside(config, places):
    safe, outside = places
    assert safe_folders.allowed(safe, config)
    assert safe_folders.allowed(safe / "notes.txt", config)
    assert safe_folders.allowed(safe / "new" / "deeper" / "file.txt", config)  # doesn't exist yet
    assert not safe_folders.allowed(outside / "secret.txt", config)
    assert not safe_folders.allowed(safe.parent, config)
    # Sharing the start of the name isn't being inside.
    (safe.parent / "safe-not").mkdir()
    assert not safe_folders.allowed(safe.parent / "safe-not" / "x.txt", config)


def test_one_folder_typed_without_a_list(config, places):
    safe, outside = places
    config.safe_folders = str(safe)  # "safe_folders": "C:/..." in config.json
    assert safe_folders.chosen(config) == [str(safe)]
    assert safe_folders.allowed(safe / "notes.txt", config)
    assert not safe_folders.allowed(outside, config)


def test_dot_dot_cant_step_out(config, places):
    safe, outside = places
    assert not safe_folders.allowed(safe / ".." / "outside" / "secret.txt", config)
    assert not safe_folders.allowed("../outside/secret.txt", config, base=safe)
    assert safe_folders.allowed("sub/../notes.txt", config, base=safe)


def test_skein_own_folder_is_always_allowed(config, places):
    assert safe_folders.allowed(config.home / "memories" / "MEMORY.md", config)


def test_home_folder_shorthand(config, tmp_path, monkeypatch):
    user = tmp_path / "user"
    (user / "projects").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("USERPROFILE", str(user))
    config.safe_folders = ["~/projects"]
    assert safe_folders.allowed("~/projects/plan.md", config)
    assert safe_folders.allowed(user / "projects" / "plan.md", config)
    assert not safe_folders.allowed("~/Documents/taxes.pdf", config)


@pytest.mark.skipif(not WINDOWS, reason="Windows ignores upper and lower case in paths")
def test_case_differences_on_windows(config, places):
    safe, outside = places
    config.safe_folders = [str(safe).upper()]
    assert safe_folders.allowed(Path(str(safe).lower()) / "notes.txt", config)
    assert safe_folders.allowed(str(safe / "NOTES.TXT").replace("\\", "/"), config)
    assert not safe_folders.allowed(str(outside).upper(), config)


def test_links_cant_step_out(config, places, memory, skills):
    safe, outside = places
    _junction(safe / "door", outside)
    assert not safe_folders.allowed(safe / "door" / "secret.txt", config)
    reg = build_registry(memory, skills)
    ctx = _ctx(config, safe)
    out, err = reg.run("read_file", {"path": "door/secret.txt"}, ctx)
    assert err and "outside" in out
    # Listing and searching the safe folder don't wander through the link either.
    out, err = reg.run("list_files", {}, ctx)
    assert not err and "notes.txt" in out and "secret" not in out
    out, err = reg.run("search_files", {"regex": "private"}, ctx)
    assert out == "No matches."


def test_file_links_cant_step_out(config, places, memory, skills):
    safe, outside = places
    try:
        os.symlink(outside / "secret.txt", safe / "shortcut.txt")
    except OSError as e:
        pytest.skip(f"can't make a file link here (Windows needs Developer Mode): {e}")
    assert not safe_folders.allowed(safe / "shortcut.txt", config)
    reg = build_registry(memory, skills)
    out, err = reg.run("read_file", {"path": "shortcut.txt"}, _ctx(config, safe))
    assert err and "outside" in out
    out, err = reg.run("search_files", {"regex": "private"}, _ctx(config, safe))
    assert out == "No matches."


# --- the file tools --------------------------------------------------------------

def test_file_tools_work_inside(config, places, memory, skills):
    safe, _ = places
    reg = build_registry(memory, skills)
    ctx = _ctx(config, safe)
    assert not reg.run("read_file", {"path": "notes.txt"}, ctx)[1]
    assert not reg.run("write_file", {"path": "sub/a.txt", "content": "one"}, ctx)[1]
    assert not reg.run("edit_file", {"path": "sub/a.txt", "old_text": "one", "new_text": "two"}, ctx)[1]
    assert (safe / "sub" / "a.txt").read_text() == "two"
    out, _ = reg.run("list_files", {}, ctx)
    assert "sub/a.txt" in out
    out, _ = reg.run("search_files", {"regex": "hello"}, ctx)
    assert "notes.txt:1:" in out


def test_file_tools_refuse_outside_without_asking(config, places, memory, skills):
    safe, outside = places
    reg = build_registry(memory, skills)
    asked: list[str] = []
    ctx = _ctx(config, safe, asked)
    secret = outside / "secret.txt"
    for name, args in [
        ("read_file", {"path": str(secret)}),
        ("write_file", {"path": str(outside / "new.txt"), "content": "x"}),
        ("edit_file", {"path": str(secret), "old_text": "private", "new_text": "public"}),
        ("list_files", {"path": str(outside)}),
        ("search_files", {"regex": "private", "path": str(outside)}),
        ("read_file", {"path": "../outside/secret.txt"}),
    ]:
        out, err = reg.run(name, args, ctx)
        assert err, name
        assert "safe folders" in out and "ask the user" in out, (name, out)
    assert asked == []  # nothing to approve: it's refused either way
    assert secret.read_text() == "private\n"
    assert not (outside / "new.txt").exists()


# --- shell commands -----------------------------------------------------------------

def _shell_approval(config, cwd, command, **extra):
    from skein.tools.shell import _approval

    return _approval({"command": command, **extra}, _ctx(config, cwd))


def test_commands_outside_safe_folders_ask_even_with_approvals_off(config, places):
    safe, outside = places
    config.approvals = "auto"
    secret = outside / "secret.txt"
    # Runs in a folder outside them.
    desc = _shell_approval(config, outside, "ls")
    assert desc and is_danger(desc) and "outside your safe folders" in desc and str(outside) in desc
    desc = _shell_approval(config, safe, "ls", workdir=str(outside))
    assert desc and is_danger(desc)
    # Names a path outside them, in all the usual ways.
    for command in (f'cat "{secret}"', f"cat {secret}", "cat ../outside/secret.txt",
                    "cd .. && ls", f"git -C {outside} status", f"python x.py --out={outside}",
                    "ls ~", "ls ~/Documents"):
        desc = _shell_approval(config, safe, command)
        assert desc and is_danger(desc), command
    # Background jobs go through the same check.
    desc = _shell_approval(config, safe, f"python -m http.server --directory {outside}", background=True)
    assert desc and is_danger(desc)


def test_environment_variables_for_the_home_folder(config, places, tmp_path, monkeypatch):
    safe, _ = places
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("USERPROFILE", str(user))
    for command in ("ls $HOME", "ls ${HOME}/x", "Get-ChildItem $env:USERPROFILE", "dir %USERPROFILE%\\Documents"):
        desc = _shell_approval(config, safe, command)
        assert desc and is_danger(desc), command


def test_commands_inside_safe_folders_dont_get_the_warning(config, places):
    safe, _ = places
    assert _shell_approval(config, safe, "ls") is None  # read-only, inside: as before
    assert _shell_approval(config, safe, f"cat {safe / 'notes.txt'}") is None
    assert _shell_approval(config, safe, "cat sub/../notes.txt") is None
    assert _shell_approval(config, safe, "ls > /dev/null") is not None  # redirection asks, as before
    assert not is_danger(_shell_approval(config, safe, "ls > /dev/null"))
    # A web address isn't a folder.
    desc = _shell_approval(config, safe, "curl https://example.com/files/a.txt -o a.txt")
    assert desc and not is_danger(desc)
    if WINDOWS:  # /s, /F and the like are switches for Windows commands
        assert not is_danger(_shell_approval(config, safe, "robocopy a b /MIR /R:1") or "")
    # Skein's own folder is fine too.
    assert _shell_approval(config, safe, f"cat {config.home / 'memories' / 'MEMORY.md'}") is None


def test_quoted_paths_and_commands(config, places):
    safe, outside = places
    spaced = safe / "My Projects"
    spaced.mkdir()
    config.safe_folders = [str(spaced)]
    # A quoted path with spaces is one path.
    assert _shell_approval(config, spaced, f'cat "{spaced / "plan.txt"}"') is None
    assert _shell_approval(config, spaced, f"cat '{spaced / 'plan.txt'}'") is None
    assert is_danger(_shell_approval(config, spaced, f'cat "{outside / "a b.txt"}"') or "")
    # A command in quotes has its words looked at.
    assert is_danger(_shell_approval(config, spaced, 'bash -c "cat ../../outside/secret.txt"') or "")
    assert is_danger(_shell_approval(config, spaced, f'powershell -Command "Get-Content {outside / "secret.txt"}"') or "")


def test_a_risky_command_outside_says_both(config, places):
    safe, outside = places
    desc = _shell_approval(config, safe, f"rm -rf {outside}")
    first = desc.splitlines()[0]
    assert is_danger(desc) and "deletes" in first and "outside your safe folders" in first


def test_no_safe_folders_no_extra_asking(config, places):
    safe, outside = places
    config.safe_folders = []
    assert _shell_approval(config, safe, f"cat {outside / 'secret.txt'}") is None
    assert _shell_approval(config, outside, "ls") is None


def test_declining_stops_the_command(config, places, memory, skills):
    safe, outside = places
    config.approvals = "auto"
    asked: list[str] = []
    out, err = build_registry(memory, skills).run(
        "run_shell", {"command": f"echo hi > {outside / 'made.txt'}"}, _ctx(config, safe, asked, answer=False))
    assert err and "declined" in out
    assert len(asked) == 1 and is_danger(asked[0])
    assert not (outside / "made.txt").exists()


def test_relative_workdir_is_taken_from_the_chat_folder(config, places):
    from skein.tools.shell import _workdir

    safe, _ = places
    (safe / "sub").mkdir()
    assert Path(_workdir({"workdir": "sub"}, _ctx(config, safe))) == safe / "sub"
    assert _shell_approval(config, safe, "ls", workdir="sub") is None
    assert is_danger(_shell_approval(config, safe, "ls", workdir="..") or "")


# --- helpers and the system prompt ------------------------------------------------------

def test_helpers_outside_safe_folders_ask(config, places):
    from skein.tools.delegate import _approval

    safe, outside = places
    config.approvals = "auto"
    look = {"helper": "claude", "task": "Have a look", "mode": "look"}
    assert _approval(look, _ctx(config, safe)) is None  # read-only helper, inside: as before
    desc = _approval({**look, "folder": str(outside)}, _ctx(config, safe))
    assert desc and is_danger(desc) and "can read files there but not change them" in desc
    desc = _approval({**look, "mode": "work", "folder": str(outside)}, _ctx(config, safe))
    assert desc and is_danger(desc) and "change files" in desc


def test_system_prompt_names_the_safe_folders(memory, skills, places):
    safe, _ = places
    text = build_system_prompt(memory, skills, safe, safe_folders=[str(safe)])
    assert f"Safe folders: {safe}" in text and "ask the user" in text
    assert "Safe folders" not in build_system_prompt(memory, skills, safe)


# --- settings ---------------------------------------------------------------------------

def test_settings_add_and_remove_safe_folders(config, workdir, tmp_path):
    (tmp_path / "projects").mkdir()
    with running_app(config, workdir, WRITE_NOTES) as (client, app, _):
        _, state = client.json("GET", "/api/state")
        assert state["config"]["safe_folders"] == [] and state["cwd_safe"] is True
        assert state["skein_home"]
        ok, _ = client.json("POST", "/api/settings", {"safe_folders": [str(tmp_path / "projects"), str(tmp_path / "projects")]})
        assert ok == 200
        assert app.config.safe_folders == [str(tmp_path / "projects")]  # once
        assert json.loads((app.config.home / "config.json").read_text())["safe_folders"] == [str(tmp_path / "projects")]
        _, state = client.json("GET", "/api/state")
        assert state["cwd_safe"] is False  # the chat's folder isn't one of them
        for bad in ([str(tmp_path / "missing")], ["relative/folder"], [""], [3], "C:/x", [str(tmp_path)] * 51):
            status, data = client.json("POST", "/api/settings", {"safe_folders": bad})
            assert status == 400, bad
        assert app.config.safe_folders == [str(tmp_path / "projects")]
        # A folder already on the list can stay after it's gone (an unplugged drive).
        (tmp_path / "projects").rmdir()
        assert client.json("POST", "/api/settings", {"safe_folders": [str(tmp_path / "projects"), str(workdir)]})[0] == 200
        _, state = client.json("GET", "/api/state")
        assert state["cwd_safe"] is True
        assert client.json("POST", "/api/settings", {"safe_folders": []})[0] == 200
        assert app.config.safe_folders == []


def test_phones_cant_change_safe_folders(phones_web, tmp_path):  # noqa: F811 - pytest fixture
    client, app = phones_web
    client.json("POST", "/api/phone/enable", {"on": True})
    key = _pair(app, client)
    status, _ = _phone_client(app).json("POST", "/api/settings", {"safe_folders": []}, token=key)
    assert status == 403
    status, _ = _phone_client(app).json("POST", "/api/settings", {"approvals": "ask"}, token=key)
    assert status == 200  # other settings still work from a phone


def test_settings_page_has_the_safe_folders_section():
    js = (Path(__file__).parent.parent / "skein" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert "Safe folders" in js and "data-safe-add" in js and "data-safe-remove" in js
    assert "guard rail, not a locked door" in js
