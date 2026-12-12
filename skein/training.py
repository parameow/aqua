"""Turn the replies you liked into lessons for your own local model.

Give a reply a thumbs up in the app and it becomes a training example: the chat up to that point,
plus the work the model did to answer (its tool calls, what they returned and its reply). A
fine-tune on these teaches an open model such as Qwen to do the things you liked, the way Skein
does them.

Only replies written by a local model are used. Replies from Claude are left out: Anthropic's
terms don't allow using Claude's answers to train other AI models.

The examples are written in the same form Skein sends to Ollama, so the model learns exactly
what it will see later.

Lessons a bigger local model made with `skein model teach` (see teach.py) are added to these.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .memory import MemoryStore
from .ollama import to_ollama_messages, tool_definitions
from .session import Session, user_text
from .skills import SkillStore
from .tools import build_registry


def training_dir(config: Config) -> Path:
    return config.home / "training"


@dataclass
class Collected:
    examples: list[dict] = field(default_factory=list)
    liked: int = 0          # thumbs up in total
    from_claude: int = 0    # liked, but written by Claude (can't be used)
    disliked: int = 0
    chats: int = 0          # chats with at least one usable example
    taught: int = 0         # lessons a bigger local model made (see teach.py), included in examples

    def summary(self) -> dict:
        return {"examples": len(self.examples), "liked": self.liked, "from_claude": self.from_claude,
                "disliked": self.disliked, "chats": self.chats, "taught": self.taught}


def _turn_start(messages: list[dict], end: int) -> int:
    """Index of the message the user typed that the reply at `end` answers."""
    for i in range(end, -1, -1):
        m = messages[i]
        if m.get("role") == "user" and user_text(m.get("content")) is not None:
            return i
    return -1


def _local(author: str) -> bool:
    return author.startswith(("ollama:", "skein:"))  # open models only, never Claude


def examples_from(session: Session, tools: list[dict]) -> tuple[list[dict], int, int, int]:
    """(examples, liked, from_claude, disliked) for one chat."""
    out: list[dict] = []
    liked = from_claude = disliked = 0
    msgs = session.messages
    for key, value in sorted(session.ratings.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else -1):
        if not key.isdigit() or int(key) >= len(msgs):
            continue
        end = int(key)
        if value < 0:
            disliked += 1
            continue
        if value <= 0 or msgs[end].get("role") != "assistant":
            continue
        liked += 1
        start = _turn_start(msgs, end)
        if start < 0:
            continue
        answer = [i for i in range(start + 1, end + 1) if msgs[i].get("role") == "assistant"]
        if not answer or not all(_local(session.authors.get(str(i), "")) for i in answer):
            from_claude += 1
            continue
        prompt = to_ollama_messages(session.system, msgs[: start + 1])
        completion = to_ollama_messages("", msgs[start + 1 : end + 1])[1:]
        # The model's reasoning, where it showed it, is part of what it should learn.
        completion = _attach_thinking(completion, msgs[start + 1 : end + 1], session.thinking, start + 1)
        for m in prompt + completion:
            m.pop("images", None)  # text-only training
        out.append({
            "id": f"{session.id}:{end}",
            "prompt": prompt,
            "completion": completion,
            "tools": tools,
            "model": session.authors.get(str(end), "").split(":", 1)[-1],
        })
    return out, liked, from_claude, disliked


def _attach_thinking(converted: list[dict], original: list[dict], thinking: dict, offset: int) -> list[dict]:
    """Copy saved reasoning onto the matching converted assistant messages."""
    idx = [offset + i for i, m in enumerate(original) if m.get("role") == "assistant"]
    assistants = [m for m in converted if m.get("role") == "assistant"]
    for m, i in zip(assistants, idx):
        if thinking.get(str(i)):
            m["thinking"] = thinking[str(i)]
    return converted


def collect(config: Config) -> Collected:
    registry = build_registry(MemoryStore(config), SkillStore(config), config.disabled_tools)
    tools = tool_definitions(registry.definitions())
    got = Collected()
    for sid in Session.list_ids(config):
        try:
            session = Session.load(config, sid)
        except (OSError, ValueError, KeyError):
            continue
        if not session.ratings:
            continue
        ex, liked, claude, disliked = examples_from(session, tools)
        got.examples += ex
        got.liked += liked
        got.from_claude += claude
        got.disliked += disliked
        got.chats += bool(ex)
    from .teach import load_lessons

    taught = load_lessons(config)
    got.taught = len(taught)
    got.examples += taught
    return got


# With a teacher's many lessons in the mix, each of yours counts this many times, so what you
# liked still shapes the model.
LIKED_WEIGHT = 3


def export(config: Config, path: Path | None = None) -> tuple[Path, Collected]:
    """Write the examples as JSON lines. Returns (file, what was collected)."""
    got = collect(config)
    path = path or training_dir(config) / "examples.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    weight = LIKED_WEIGHT if got.taught else 1
    with tmp.open("w", encoding="utf-8") as f:
        for ex in got.examples:
            line = json.dumps(ex, ensure_ascii=False) + "\n"
            f.write(line * (1 if str(ex.get("id", "")).startswith("teach:") else weight))
    tmp.replace(path)
    return path, got


def rate(config: Config, session_id: str, index: int, value: int) -> int:
    """Set the thumbs up (1), down (-1) or nothing (0) on a reply of a saved chat."""
    if value not in (-1, 0, 1):
        raise ValueError("value must be -1, 0 or 1")
    Session.file_for(config, session_id)
    session = Session.load(config, session_id)
    if not (0 <= index < len(session.messages)) or session.messages[index].get("role") != "assistant":
        raise ValueError("no reply there")
    if value:
        session.ratings[str(index)] = value
    else:
        session.ratings.pop(str(index), None)
    session.save()
    return value
