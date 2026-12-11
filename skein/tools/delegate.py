"""The delegate tool: hand a job to another AI agent (see skein/team.py)."""

from __future__ import annotations

import os

from .. import team
from . import safe_folders
from .base import Tool, ToolContext, ToolError
from .danger import DANGER_MARK


def _workdir(args: dict, ctx: ToolContext) -> str:
    return os.path.abspath(os.path.expanduser(args.get("folder") or str(ctx.cwd)))


def _approval(args: dict, ctx: ToolContext) -> str | None:
    helper = team.HELPERS.get(args.get("helper", ""))
    if helper is None:
        return None  # the handler reports the mistake
    task = args.get("task", "").strip()
    if len(task) > 600:
        task = task[:600] + "..."
    where = _workdir(args, ctx)
    # A helper can't be kept inside the safe folders, so starting one outside them always asks.
    mark = "" if safe_folders.allowed(where, ctx.config) else f"{DANGER_MARK}{safe_folders.warning([where])}\n"
    if args.get("mode") == "work":
        return (
            f"{mark}Let {helper.name} ({helper.product}) work in {where}. It can change files and run "
            f"commands there on its own.\n\nTask: {task}"
        )
    if helper.always_ask:
        return (
            f"{mark}Ask {helper.name} ({helper.product}) to look into this in {where}. It's told not to "
            f"change anything, but {helper.product} can't be locked to read-only.\n\nTask: {task}"
        )
    if mark:
        return (
            f"{mark}Ask {helper.name} ({helper.product}) to look into this in {where}. It can read "
            f"files there but not change them.\n\nTask: {task}"
        )
    return None  # look mode is enforced read-only by the helper itself


def _run(args: dict, ctx: ToolContext) -> str:
    try:
        return team.run(
            args["helper"],
            args["task"],
            args.get("mode") or "look",
            _workdir(args, ctx),
            ctx.config,
            cancelled=ctx.cancelled,
            progress=ctx.progress,
        )
    except team.HelperError as e:
        raise ToolError(str(e)) from e


delegate_tool = Tool(
    name="delegate",
    description=(
        "Hand a job to another AI agent on this computer and wait for its answer (this can take "
        "several minutes). The helper can't see this conversation, so the task must say everything "
        "it needs: the goal, which files, constraints, and what to report back. mode 'look' = it "
        "only reads and answers (questions, research, reviews). mode 'work' = it may create and "
        "change files and run commands inside folder. See 'Your team' in the system prompt for "
        "who is installed and what each is good at. Several delegate calls in one reply run at "
        "the same time."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "helper": {
                "type": "string",
                "enum": list(team.HELPERS),
                "description": "claude (Anthropic), chatgpt (OpenAI Codex), antigravity or gemini (Google)",
            },
            "task": {"type": "string", "description": "Complete, self-contained instructions."},
            "mode": {"type": "string", "enum": ["look", "work"], "description": "Default look."},
            "folder": {
                "type": "string",
                "description": "Folder the helper works in. Defaults to the current working directory.",
            },
        },
        "required": ["helper", "task"],
    },
    handler=_run,
    approval=_approval,
)
