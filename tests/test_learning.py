from __future__ import annotations

from skein.prompt import build_system_prompt
from skein.skills import parse_skill
from skein.tools import build_registry


def test_memory_add_replace_remove(memory):
    assert "Saved" in memory.add("user", "Name is Sam")
    memory.add("user", "Prefers short answers")
    assert memory.entries("user") == ["Name is Sam", "Prefers short answers"]
    assert "Already" in memory.add("user", "Name is Sam")
    memory.replace("user", "short", "Prefers very short answers")
    assert memory.entries("user")[1] == "Prefers very short answers"
    memory.remove("user", "Sam")
    assert memory.entries("user") == ["Prefers very short answers"]
    assert memory.entries("memory") == []


def test_memory_limit_and_ambiguity(memory):
    memory.config.memory_char_limit = 30
    memory.add("memory", "a" * 20)
    try:
        memory.add("memory", "b" * 20)
    except ValueError as e:
        assert "limit" in str(e)
    else:
        raise AssertionError("expected the limit to be enforced")
    memory.config.memory_char_limit = 1000
    memory.add("memory", "repo uses pytest")
    memory.add("memory", "repo uses ruff")
    try:
        memory.replace("memory", "repo uses", "x")
    except ValueError as e:
        assert "2 entries" in str(e)


def test_memory_tool(memory, skills, ctx):
    reg = build_registry(memory, skills)
    out, err = reg.run("memory", {"action": "add", "target": "user", "content": "Likes tea"}, ctx)
    assert not err and "Saved" in out
    out, err = reg.run("memory", {"action": "remove", "target": "user"}, ctx)
    assert err and "old_text" in out
    out, err = reg.run("memory", {"action": "remove", "target": "user", "old_text": "coffee"}, ctx)
    assert err and "No entry" in out
    out, err = reg.run("memory", {"action": "add", "target": "nope", "content": "x"}, ctx)
    assert err


def test_skill_lifecycle_via_tools(memory, skills, ctx):
    reg = build_registry(memory, skills)
    out, err = reg.run(
        "skill_manage",
        {"action": "create", "name": "deploy-site", "description": "Deploy the static site",
         "content": "1. Build\n2. Upload"},
        ctx,
    )
    assert not err, out
    out, err = reg.run("skill_manage", {"action": "create", "name": "deploy-site",
                                         "description": "d", "content": "c"}, ctx)
    assert err and "exists" in out
    out, err = reg.run("skill_view", {"name": "deploy-site"}, ctx)
    assert not err and "2. Upload" in out
    out, err = reg.run("skill_manage", {"action": "update", "name": "deploy-site",
                                         "content": "1. Build\n2. Upload\n3. Purge cache"}, ctx)
    assert not err
    skill = skills.get("deploy-site")
    assert skill.description == "Deploy the static site" and "Purge cache" in skill.body
    assert "deploy-site: Deploy the static site" in skills.render_index()
    out, err = reg.run("skill_manage", {"action": "create", "name": "Bad Name",
                                         "description": "d", "content": "c"}, ctx)
    assert err and "lowercase" in out
    out, err = reg.run("skill_manage", {"action": "delete", "name": "deploy-site"}, ctx)
    assert not err and skills.list() == []
    out, err = reg.run("skill_view", {"name": "deploy-site"}, ctx)
    assert err


def test_parse_skill_without_front_matter(tmp_path):
    p = tmp_path / "thing" / "SKILL.md"
    s = parse_skill("just steps", p)
    assert s.name == "thing" and s.body == "just steps" and s.description == ""


def test_system_prompt_includes_memory_and_skills(memory, skills, workdir):
    memory.add("user", "Name is Sam")
    skills.save("backup-photos", "Back up the photo library", "rsync ...")
    prompt = build_system_prompt(memory, skills, workdir)
    assert "Name is Sam" in prompt
    assert "backup-photos: Back up the photo library" in prompt
    assert str(workdir) in prompt
