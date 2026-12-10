"""Turning tool calls and saved conversations into things people can read.
Shared by the terminal and the app window."""

from __future__ import annotations

import datetime
import difflib
import re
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
    if name == "schedule":
        action = args.get("action", "")
        if action == "create":
            return f"{args.get('name') or args.get('task', '')}, {args.get('when', '')}".strip(", ")
        return f"{action} {args.get('id', '')}".strip()
    if name == "recall":
        return args.get("query", "")
    if name == "todo":
        items = args.get("todos")
        if not isinstance(items, list):
            return "read the checklist"
        done = sum(1 for t in items if isinstance(t, dict) and t.get("status") == "completed")
        now = next((t.get("content", "") for t in items if isinstance(t, dict) and t.get("status") == "in_progress"), "")
        return (f"{now} · " if now else "") + f"{done} of {len(items)} done"
    if name == "ask_user":
        return args.get("question", "")
    if name == "process":
        return f"{args.get('action', '')} {args.get('id', '')}".strip()
    if name in ("skill_view", "skill_manage"):
        return f"{args.get('action', 'view')} {args.get('name', '')}".strip()
    return ", ".join(f"{k}={v!r}" for k, v in args.items())


def text_diff(old: str, new: str, limit: int = 60) -> list[str]:
    """A unified diff of two snippets as lines starting with '+', '-', ' ' or '@@'."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    lines = [
        line
        for line in difflib.unified_diff(old_lines, new_lines, lineterm="", n=2)
        if not line.startswith(("---", "+++"))
    ]
    if not lines and old != new:  # only whitespace at the ends differs
        lines = [f"-{l}" for l in old_lines] + [f"+{l}" for l in new_lines]
    if len(lines) > limit:
        lines = lines[:limit] + [f"@@ ... {len(lines) - limit} more lines"]
    return lines


def tool_meta(name: str, args: dict) -> dict:
    """Extra details the app window shows on a tool card."""
    if not isinstance(args, dict):
        return {}
    if name == "delegate":
        from .team import HELPERS

        helper = HELPERS.get(args.get("helper", ""))
        return {
            "helper": args.get("helper", ""),
            "helper_name": helper.name if helper else args.get("helper", ""),
            "maker": helper.maker if helper else "",
            "mode": "work" if args.get("mode") == "work" else "look",
            "folder": args.get("folder") or "",
            "task": str(args.get("task", "")),
        }
    if name == "edit_file" and isinstance(args.get("old_text"), str) and isinstance(args.get("new_text"), str):
        return {"path": args.get("path", ""), "diff": text_diff(args["old_text"], args["new_text"])}
    if name == "write_file" and isinstance(args.get("content"), str):
        return {"path": args.get("path", ""), "chars": len(args["content"]),
                "lines": args["content"].count("\n") + 1}
    return {}


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def display_items(
    messages: list[dict],
    times: dict | None = None,
    thinking: dict | None = None,
    undo: dict | None = None,
    authors: dict | None = None,
    ratings: dict | None = None,
) -> list[dict]:
    """Convert a saved conversation into a flat list of items to show.

    kinds: user, assistant (markdown text), tool (a call with its result), web (a
    server-side web search or fetch), notice (something the app told the model).
    thinking: reasoning by assistant message index; undo: tool id -> "ready" | "reverted".
    authors and ratings (by message index) mark replies a local model wrote, and the thumbs given."""
    from .session import is_note

    items: list[dict] = []
    tools: dict[str, dict] = {}
    for index, m in enumerate(messages):
        role, content = m.get("role"), m.get("content")
        if role == "user":
            if isinstance(content, str):
                items.append({"kind": "user", "text": content, "msg": index})
                continue
            images = sum(1 for b in content or [] if b.get("type") == "image")
            texts = []
            for b in content or []:
                if b.get("type") == "tool_result":
                    item = tools.get(b.get("tool_use_id", ""))
                    if item is not None:
                        item["output"] = _result_text(b.get("content"))
                        item["is_error"] = bool(b.get("is_error"))
                        item["status"] = "error" if item["is_error"] else "done"
                elif is_note(b):
                    items.append({"kind": "notice", "message": b["text"].split(": ", 1)[-1].rstrip(")")})
                elif b.get("type") == "text":
                    texts.append(b.get("text", ""))
            if texts or images:
                items.append({"kind": "user", "text": "\n".join(texts), "msg": index, "images": images})
        elif role == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            thought = (thinking or {}).get(str(index), "")
            for b in blocks:
                btype = b.get("type")
                if btype == "thinking" and str(b.get("thinking") or "").strip():
                    thought = (thought + "\n\n" + b["thinking"]).strip()
                elif btype == "text" and b.get("text", "").strip():
                    if items and items[-1]["kind"] == "assistant" and not thought:
                        items[-1]["text"] += "\n\n" + b["text"]
                    else:
                        items.append({"kind": "assistant", "text": b["text"], **({"thinking": thought} if thought else {})})
                        thought = ""
                    # The reply's message, for 👍/👎 (only local models' replies can teach one).
                    items[-1]["msg"] = index
                    if str((authors or {}).get(str(index), "")).startswith(("ollama:", "skein:")):
                        items[-1]["local"] = True
                        if (ratings or {}).get(str(index)):
                            items[-1]["rating"] = ratings[str(index)]
                    else:
                        items[-1].pop("local", None)
                        items[-1].pop("rating", None)
                elif btype == "tool_use":
                    if thought:  # reasoning before a step: keep it with a (textless) reply
                        items.append({"kind": "assistant", "text": "", "thinking": thought})
                        thought = ""
                    tid = b.get("id", "")
                    item = {
                        "kind": "tool",
                        "id": tid,
                        "name": b.get("name", ""),
                        "summary": summarize_args(b.get("name", ""), b.get("input") or {}),
                        "output": "",
                        "is_error": False,
                        "status": "pending",
                        "meta": tool_meta(b.get("name", ""), b.get("input") or {}),
                        "elapsed": (times or {}).get(tid),
                    }
                    if (undo or {}).get(tid):
                        item["undo"] = undo[tid]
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
            if thought:
                items.append({"kind": "assistant", "text": "", "thinking": thought})
    return items


_TOOL_VERBS = {
    "run_shell": "Ran", "read_file": "Read", "write_file": "Wrote", "edit_file": "Edited",
    "list_files": "Listed", "search_files": "Searched for", "memory": "Memory",
    "skill_view": "Opened skill", "skill_manage": "Skill", "delegate": "Asked",
    "web_search": "Searched the web for", "web_fetch": "Read",
}


def export_filename(title: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", title or "", flags=re.UNICODE).strip()
    slug = re.sub(r"[\s_]+", "-", slug)[:60].strip("-")
    return (slug or "chat") + ".md"


def export_markdown(title: str, messages: list[dict], assistant: str = "Skein", model: str = "") -> str:
    """The conversation as a Markdown document, with one line per tool call."""
    today = datetime.date.today().isoformat()
    lines = [f"# {title or 'Chat'}", "", f"_Exported from {assistant} on {today}" + (f" · {model}_" if model else "_"), ""]
    speaker, in_tools = None, False
    for item in display_items(messages):
        kind = item["kind"]
        if kind == "notice" or (kind == "assistant" and not item["text"].strip()):
            continue
        if in_tools and kind in ("user", "assistant"):
            lines.append("")
            in_tools = False
        if kind == "user":
            pics = item.get("images") or 0
            note = [f"_({pics} image{'s' if pics != 1 else ''} attached)_", ""] if pics else []
            lines += ["## You", "", *note, *([item["text"].strip(), ""] if item["text"].strip() else [])]
            speaker = "user"
            continue
        if speaker != "assistant":
            lines += [f"## {assistant}", ""]
            speaker = "assistant"
        if kind == "assistant":
            lines += [item["text"].strip(), ""]
            continue
        verb = _TOOL_VERBS.get(item["name"], item["name"])
        state = ""
        if kind == "tool":
            state = " (failed)" if item["is_error"] else "" if item["status"] == "done" else " (no result)"
        summary = item["summary"].replace("`", "'")
        lines.append(f"- *{verb}* `{summary}`{state}")
        in_tools = True
    return "\n".join(lines).rstrip() + "\n"
