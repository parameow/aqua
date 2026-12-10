"""Learning in the background: every so often, look back over the chat and save what's worth keeping.

After every few of your messages (or a run of tool calls), a quiet copy of the agent reads the
conversation so far and decides whether to update its memory (facts about you and your setup)
and its skills (procedures worth reusing). It can only use the memory, skill and file-reading
tools; nothing else is allowed. It runs in a background thread and never adds to your chat.

The idea and the shape of the prompts come from Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

import copy
import threading
from typing import Any

ALLOWED = {"memory", "skill_view", "skill_manage", "read_file", "search_files", "list_files"}
MAX_ROUNDS = 8

MEMORY_PROMPT = """\
Look back over the conversation above and decide whether anything belongs in your memory.

Memory has two parts:
- target "user": who the user is: name, role, preferences, habits, how they like to work, \
corrections they gave you.
- target "memory": facts about their computer, projects and tools, and lessons from your mistakes.
One fact goes in one place, never both.

Save only facts that came up in this conversation and will still matter in a week. Don't turn a \
one-off request into a standing preference unless the user said so ("always", "from now on", \
"remember"). Write facts plainly ("Prefers short answers"), not as orders to yourself. Update an \
existing entry rather than adding a near-duplicate. If nothing is worth saving, say "Nothing to save." and stop."""

SKILL_PROMPT = """\
Look back over the conversation above and decide whether your skill library should change.

Worth a skill update: you worked out a non-obvious way to do something that will come up again; \
the user corrected how you did a task; a skill you used turned out wrong or out of date.
In order of preference: (1) fix or extend a skill you used here; (2) extend an existing skill on \
the same subject; (3) write a new skill for a general kind of task (not a one-off). Read a skill \
with skill_view before changing it.
Don't save: things that only failed because of this computer's state, temporary errors, \
one-off stories, or anything you didn't get working.
If nothing is worth changing, say "Nothing to change." and stop."""


class _QuietUI:
    """The review shows nothing and can't ask for anything."""

    surface = "review"
    origin = "review"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def text(self, delta: str) -> None: ...
    def thinking(self, delta: str) -> None: ...
    def block_end(self) -> None: ...
    def tool_result(self, name: str, output: str, is_error: bool) -> None: ...
    def server_tool(self, name: str, args: dict) -> None: ...
    def notice(self, message: str) -> None: ...

    def tool_call(self, name: str, args: dict) -> None:
        self.calls.append((name, args))

    def approve(self, description: str) -> bool:
        return False


class _Limited:
    """The agent's tools, offered exactly as before (so the cached prompt still matches), but
    only memory, skills and reading files actually run."""

    def __init__(self, registry: Any):
        self._registry = registry

    def definitions(self) -> list[dict]:
        return self._registry.definitions()

    def names(self) -> list[str]:
        return self._registry.names()

    def get(self, name: str):
        return self._registry.get(name)

    def run(self, name: str, args: Any, ctx: Any) -> tuple[str, bool]:
        if name not in ALLOWED:
            return "Not available while reviewing: only memory, skills and reading files.", True
        return self._registry.run(name, args, ctx)


class _Scratch:
    """A copy of the chat that is never saved."""

    def __init__(self, session: Any):
        self.__dict__.update({k: copy.deepcopy(v) for k, v in vars(session).items() if k != "config"})
        self.config = session.config
        self.id = f"{session.id}-review"

    def save(self) -> None:
        pass

    @property
    def path(self):  # pragma: no cover - never written
        return self.config.sessions_dir / f"{self.id}.json"


def due(agent: Any) -> tuple[bool, bool]:
    """(memory, skills): which reviews are due for this chat."""
    cfg = agent.config
    counts = agent.session.review
    every = max(2, int(cfg.review_every or 10))
    memory = cfg.tool_enabled("memory") and counts.get("turns", 0) >= every
    skills = cfg.tool_enabled("skills") and counts.get("tools", 0) >= every
    return memory, skills


def after_turn(agent: Any, tool_calls: int) -> threading.Thread | None:
    """Count the turn, and start a review in the background when one is due."""
    cfg = agent.config
    ui_kind = getattr(agent.ui, "surface", "")
    if not cfg.learning_reviews or getattr(agent.ui, "headless", False) or ui_kind == "review":
        return None
    counts = agent.session.review
    counts["turns"] = counts.get("turns", 0) + 1
    counts["tools"] = counts.get("tools", 0) + tool_calls
    memory, skills = due(agent)
    if not (memory or skills) or getattr(agent, "_reviewing", False):
        return None
    if memory:
        counts["turns"] = 0
    if skills:
        counts["tools"] = 0
    agent.session.save()
    agent._reviewing = True
    thread = threading.Thread(target=_review, args=(agent, memory, skills), name="skein-review", daemon=True)
    thread.start()
    return thread


def _review(agent: Any, memory: bool, skills: bool) -> None:
    from .agent import Agent

    try:
        prompt = "\n\n---\n\n".join([p for p, on in ((MEMORY_PROMPT, memory), (SKILL_PROMPT, skills)) if on])
        ui = _QuietUI()
        scratch = _Scratch(agent.session)
        reviewer = Agent(agent.config, agent.client, ui, cwd=agent.cwd, session=scratch,
                         backend=agent.backend if agent.backend is not None else None)
        reviewer.registry = _Limited(reviewer.registry)
        reviewer.billing_source = "learning"
        reviewer.max_rounds = MAX_ROUNDS
        reviewer.run(prompt)
        changed = [(n, a) for n, a in ui.calls if n in ("memory", "skill_manage")]
        if changed:
            learned = getattr(agent.ui, "learned", None)
            if callable(learned):
                learned(_describe(changed))
    except Exception:  # noqa: BLE001 - a failed review must never disturb the chat
        pass
    finally:
        agent._reviewing = False


def _describe(calls: list[tuple[str, dict]]) -> str:
    mem = sum(1 for n, _ in calls if n == "memory")
    skills = sorted({str(a.get("name", "")) for n, a in calls if n == "skill_manage" and a.get("name")})
    parts = []
    if mem:
        parts.append("updated its memory")
    if skills:
        parts.append("updated the skill" + ("s " if len(skills) > 1 else " ") + ", ".join(skills))
    return " and ".join(parts) or "learned something"
