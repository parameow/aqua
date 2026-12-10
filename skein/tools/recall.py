"""recall: search earlier chats, so Skein can pick up where you left off."""

from __future__ import annotations

import datetime
import json
import re

from ..session import Session, is_note
from .base import Tool, ToolContext, ToolError

MAX_SESSIONS = 600
STOP = {"the", "and", "for", "that", "this", "with", "what", "was", "were", "from", "have", "you", "your",
        "about", "did", "can", "how", "when", "where", "which", "our", "its", "are", "but", "not"}


def _texts(messages: list) -> list[tuple[str, str]]:
    """(who, text) for what was said in a chat: the user's words and Skein's replies."""
    out = []
    for m in messages:
        role = "You" if m.get("role") == "user" else "Skein"
        content = m.get("content")
        if isinstance(content, str):
            out.append((role, content))
            continue
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "text" and not is_note(b) and b.get("text"):
                out.append((role, b["text"]))
    return out


def search_sessions(config, query: str, exclude: str = "", limit: int = 5) -> list[dict]:
    """Past chats that best match the words of the query, with the lines that match."""
    words = [w for w in re.findall(r"[\w'-]+", query.lower()) if len(w) > 2 and w not in STOP]
    phrase = " ".join(query.lower().split())
    if not words and len(phrase) < 2:
        return []
    found = []
    for sid in Session.list_ids(config)[:MAX_SESSIONS]:
        if sid == exclude:
            continue
        path = config.sessions_dir / f"{sid}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        title = str(data.get("title") or "Untitled")
        texts = _texts(data.get("messages", []))
        score = 0.0
        hits: list[tuple[float, str]] = []
        for who, text in texts:
            low = text.lower()
            n = sum(low.count(w) for w in words) + (3 if phrase in low else 0)
            if n:
                score += n
                at = min((low.find(w) for w in words if w in low), default=low.find(phrase))
                start = max(0, at - 120)
                snippet = " ".join(text[start: at + 280].split())
                hits.append((n, f"{who}: {'…' if start else ''}{snippet}{'…' if at + 280 < len(text) else ''}"))
        score += 2 * sum(w in title.lower() for w in words)
        if score <= 0:
            continue
        hits.sort(key=lambda h: -h[0])
        when = datetime.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
        found.append({"id": sid, "title": title, "date": when, "score": score, "mtime": path.stat().st_mtime,
                      "snippets": [h[1] for h in hits[:3]], "source": data.get("source") or ""})
    found.sort(key=lambda f: (-f["score"], -f["mtime"]))
    return found[:limit]


def _handler(args: dict, ctx: ToolContext) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("query is empty")
    limit = max(1, min(int(args.get("limit") or 5), 10))
    results = search_sessions(ctx.config, query, exclude=ctx.session_id, limit=limit)
    if not results:
        return f"No earlier chats mention {query!r}."
    parts = []
    for r in results:
        where = f" (on {r['source'].title()})" if r["source"] in ("telegram", "discord") else ""
        parts.append(f"## {r['title']} — {r['date']}{where}\n" + "\n".join(f"- {s}" for s in r["snippets"]))
    return "\n\n".join(parts)


recall_tool = Tool(
    name="recall",
    description=(
        "Search your earlier chats with this user (not this one) by keywords. Returns the best-matching "
        "chats with their date and the lines that matched. Use it when the user refers to something "
        "from a past conversation, or when what you did before would help now."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keywords to look for, e.g. 'backup script rsync'."},
            "limit": {"type": "integer", "description": "How many chats to return (1-10, default 5)."},
        },
        "required": ["query"],
    },
    handler=_handler,
)
