"""A checklist the model keeps for jobs with several steps, so nothing gets dropped.

It's saved with the chat, and every call returns the whole list, so the user sees the plan and
how far along it is. Modelled on the todo tool in Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

from .base import Tool, ToolContext, ToolError

STATUSES = ("pending", "in_progress", "completed", "cancelled")
MARKS = {"completed": "[x]", "in_progress": "[>]", "pending": "[ ]", "cancelled": "[~]"}
MAX_ITEMS = 100
MAX_CHARS = 500


def render(todos: list[dict]) -> str:
    if not todos:
        return "The checklist is empty."
    done = sum(t["status"] == "completed" for t in todos)
    active = [t for t in todos if t["status"] != "cancelled"]
    lines = [f"Checklist: {done} of {len(active)} done"]
    for t in todos:
        lines.append(f"{MARKS[t['status']]} {t['id']}. {t['content']}")
    return "\n".join(lines)


def _clean(items: list) -> list[dict]:
    out: dict[str, dict] = {}
    for raw in items:
        if not isinstance(raw, dict):
            raise ToolError("each item must be an object with id, content and status")
        tid = str(raw.get("id", "")).strip()[:40]
        content = " ".join(str(raw.get("content", "")).split())[:MAX_CHARS]
        status = raw.get("status", "pending")
        if not tid:
            raise ToolError("every item needs an id")
        if status not in STATUSES:
            raise ToolError(f"status must be one of {', '.join(STATUSES)}")
        out[tid] = {"id": tid, "content": content, "status": status}
    return list(out.values())


def _todo(args: dict, ctx: ToolContext) -> str:
    session = ctx.session
    current: list[dict] = list(getattr(session, "todos", None) or [])
    if "todos" not in args:
        return render(current)
    items = args["todos"]
    if args.get("merge"):
        by_id = {t["id"]: dict(t) for t in current}
        for item in items if isinstance(items, list) else []:
            tid = str((item or {}).get("id", "")).strip() if isinstance(item, dict) else ""
            if tid in by_id:
                for key in ("content", "status"):
                    if key in item:
                        by_id[tid][key] = item[key]
            else:
                by_id[tid] = item
        new = _clean(list(by_id.values()))
    else:
        new = _clean(items)
    for t in new:
        if not t["content"]:
            raise ToolError(f"item {t['id']} has no text")
    if len(new) > MAX_ITEMS:
        raise ToolError(f"at most {MAX_ITEMS} items")
    if session is not None:
        session.todos = new
    return render(new)


todo_tool = Tool(
    name="todo",
    description=(
        "Keep a checklist for work with 3 or more steps, or when the user asks for several things. "
        "Write the plan first, then keep it current: exactly one item in_progress at a time, mark an "
        "item completed only once it's really done and checked, and cancel items you drop (add a "
        "revised one if something failed). For 'do all N things' jobs, list each one so none is "
        "forgotten. The list is shown to the user. Call with no fields to read it; every call returns "
        "the whole list."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "todos": {
                "type": "array",
                "description": "The items, in order of priority.",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "Short unique id, e.g. '1', '2'."},
                        "content": {"type": "string", "description": "What to do, in a few words."},
                        "status": {"type": "string", "enum": list(STATUSES)},
                    },
                    "required": ["id", "content", "status"],
                },
            },
            "merge": {
                "type": "boolean",
                "description": "true: update items by id and add new ones. false (default): replace the whole list.",
            },
        },
    },
    handler=_todo,
)
