"""Turning tool calls and saved conversations into things people can read.
Shared by the terminal and the app window."""

from __future__ import annotations

from typing import Any


def summarize_args(name: str, args: dict, limit: int = 160) -> str:
    """A short, one-line description of a tool call's input."""
    text = " ".join(str(_summary(name, args)).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _summary(name: str, args: dict) -> str:
    if not isinstance(args, dict):
        return ""
    if name == "run_shell":
        return args.get("command", "")
    if name in ("read_file", "write_file", "edit_file"):
        return args.get("path", "")
    if name == "list_files":
        return " ".join(x for x in (args.get("path") or ".", args.get("pattern") or "") if x)
    if name == "search_files":
        return f"{args.get('regex', '')}  in {args.get('path') or '.'}"
    if name == "web_search":
        return args.get("query", "")
    if name == "web_fetch":
        return args.get("url", "")
    if name == "memory":
        return f"{args.get('action')} {args.get('target')}: {args.get('content') or args.get('old_text') or ''}"
    if name == "delegate":
        from .team import HELPERS

        helper = HELPERS.get(args.get("helper", ""))
        return f"{helper.name if helper else args.get('helper', '')}: {args.get('task', '')}"
    if name in ("skill_view", "skill_manage"):
        return f"{args.get('action', 'view')} {args.get('name', '')}".strip()
    return ", ".join(f"{k}={v!r}" for k, v in args.items())


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def display_items(messages: list[dict]) -> list[dict]:
    """Convert a saved conversation into a flat list of items to show.

    kinds: user, assistant (markdown text), tool (a call with its result), web (a
    server-side web search or fetch)."""
    items: list[dict] = []
    tools: dict[str, dict] = {}
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "user":
            if isinstance(content, str):
                items.append({"kind": "user", "text": content})
                continue
            for b in content or []:
                if b.get("type") == "tool_result":
                    item = tools.get(b.get("tool_use_id", ""))
                    if item is not None:
                        item["output"] = _result_text(b.get("content"))
                        item["is_error"] = bool(b.get("is_error"))
                        item["status"] = "error" if item["is_error"] else "done"
                elif b.get("type") == "text":
                    items.append({"kind": "user", "text": b.get("text", "")})
        elif role == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            for b in blocks:
                btype = b.get("type")
                if btype == "text" and b.get("text", "").strip():
                    if items and items[-1]["kind"] == "assistant":
                        items[-1]["text"] += "\n\n" + b["text"]
                    else:
                        items.append({"kind": "assistant", "text": b["text"]})
                elif btype == "tool_use":
                    item = {
                        "kind": "tool",
                        "id": b.get("id", ""),
                        "name": b.get("name", ""),
                        "summary": summarize_args(b.get("name", ""), b.get("input") or {}),
                        "output": "",
                        "is_error": False,
                        "status": "pending",
                    }
                    tools[item["id"]] = item
                    items.append(item)
                elif btype == "server_tool_use":
                    items.append(
                        {
                            "kind": "web",
                            "name": b.get("name", ""),
                            "summary": summarize_args(b.get("name", ""), b.get("input") or {}),
                        }
                    )
    return items
