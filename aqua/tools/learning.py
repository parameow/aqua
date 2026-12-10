"""Tools the agent uses to remember things and to write itself skills."""

from __future__ import annotations

from ..memory import MemoryStore
from ..skills import SkillStore
from .base import Tool, ToolContext, ToolError


def memory_tool(store: MemoryStore) -> Tool:
    def handler(args: dict, ctx: ToolContext) -> str:
        action, target = args["action"], args["target"]
        try:
            if action == "add":
                if not args.get("content"):
                    raise ToolError("add needs content")
                return store.add(target, args["content"])
            if not args.get("old_text"):
                raise ToolError(f"{action} needs old_text, a snippet that identifies the entry")
            if action == "replace":
                if not args.get("content"):
                    raise ToolError("replace needs content")
                return store.replace(target, args["old_text"], args["content"])
            return store.remove(target, args["old_text"])
        except ValueError as e:
            raise ToolError(str(e)) from e

    return Tool(
        name="memory",
        description=(
            "Save, update or delete a long-term memory entry. Memory persists across sessions and is "
            "shown to you at the start of every session. target 'user' is for facts about the user "
            "(name, role, preferences, how they like to work); target 'memory' is for your own notes "
            "(environment details, project conventions, lessons from mistakes). Save things that will "
            "matter in future sessions, without being asked. Keep entries short and specific. Don't save "
            "temporary task state or anything easy to rediscover. Space is limited: when near the limit, "
            "merge or remove old entries with replace/remove."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "replace", "remove"]},
                "target": {"type": "string", "enum": ["memory", "user"]},
                "content": {"type": "string", "description": "Entry text, for add and replace."},
                "old_text": {
                    "type": "string",
                    "description": "A unique snippet of the existing entry, for replace and remove.",
                },
            },
            "required": ["action", "target"],
        },
        handler=handler,
    )


def skill_view_tool(store: SkillStore) -> Tool:
    def handler(args: dict, ctx: ToolContext) -> str:
        try:
            skill = store.get(args["name"])
        except ValueError as e:
            raise ToolError(str(e)) from e
        if skill is None:
            names = ", ".join(s.name for s in store.list()) or "none"
            raise ToolError(f"No skill named {args['name']!r}. Available: {names}")
        return f"# Skill: {skill.name}\n{skill.description}\n\n{skill.body}"

    return Tool(
        name="skill_view",
        description=(
            "Load the full instructions of one of your saved skills. Call this before starting a task "
            "that a skill in your skills list covers, and follow it."
        ),
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=handler,
    )


def skill_manage_tool(store: SkillStore) -> Tool:
    def handler(args: dict, ctx: ToolContext) -> str:
        action, name = args["action"], args["name"]
        try:
            if action == "delete":
                store.delete(name)
                return f"Deleted skill {name}"
            existing = store.get(name)
            if action == "create" and existing:
                raise ToolError(f"Skill {name!r} exists; use action 'update' to change it")
            if action == "update" and not existing:
                raise ToolError(f"No skill named {name!r}; use action 'create'")
            description = args.get("description") or (existing.description if existing else "")
            body = args.get("content") or (existing.body if existing else "")
            path, created = store.save(name, description, body)
            return f"{'Created' if created else 'Updated'} skill {name} at {path}"
        except ValueError as e:
            raise ToolError(str(e)) from e

    return Tool(
        name="skill_manage",
        description=(
            "Create, update or delete one of your skills: a reusable, step-by-step procedure saved as "
            "markdown. Create one after you finish a task that took real work to figure out (several "
            "tool calls, trial and error, or a non-obvious fix) and is likely to come up again. Update a "
            "skill when you used it and found it wrong, incomplete or outdated. A good skill says when "
            "to use it, the exact steps and commands, and the pitfalls."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "update", "delete"]},
                "name": {
                    "type": "string",
                    "description": "lowercase-with-hyphens, e.g. 'deploy-static-site'.",
                },
                "description": {
                    "type": "string",
                    "description": "One line: what the skill does and when to use it.",
                },
                "content": {
                    "type": "string",
                    "description": "Markdown body: steps, commands, pitfalls. For update, the full new body.",
                },
            },
            "required": ["action", "name"],
        },
        handler=handler,
    )
