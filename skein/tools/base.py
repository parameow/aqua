"""Tool registry: each tool is a JSON schema plus a Python handler."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import Config


class ToolError(Exception):
    """Raised by a handler to report a failure back to the model as is_error."""


@dataclass
class ToolContext:
    config: Config
    cwd: Any  # pathlib.Path; the directory Skein was started in
    # Called with a human-readable description; returns True to allow the action.
    approve: Callable[[str], bool] = lambda _desc: True
    # Returns True once the user has asked to stop (long-running tools poll it).
    cancelled: Callable[[], bool] = lambda: False
    # Called with output as it arrives (a command's lines, a helper's progress).
    progress: Callable[[str], None] = lambda _text: None
    # Called with a file's path right before a tool changes it, so it can be undone.
    checkpoint: Callable[[Any], None] = lambda _path: None
    # Where the conversation is happening: "app", "terminal", "telegram:<chat>" or "discord:<channel>".
    origin: str = "app"
    # The chat this is (so recall can leave it out).
    session_id: str = ""
    # The chat itself (the checklist lives on it). None outside a chat.
    session: Any = None
    # Asks the user a question (with optional choices) and returns the answer, or None if
    # nobody answered. None when nobody is there to ask (scheduled runs).
    ask: Callable[[str, list], str | None] | None = None


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict, ToolContext], str]
    # Optional: given the input, return a description if the call needs approval.
    approval: Callable[[dict, ToolContext], str | None] | None = None
    extra: dict = field(default_factory=dict)

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            # Stream large inputs (file contents) as they're generated. The API
            # doesn't validate them in this mode, so validate_input() does.
            "eager_input_streaming": True,
            **self.extra,
        }


_JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


def validate_input(schema: dict, args: Any) -> str | None:
    """Return an error message if args doesn't match the (flat) schema, else None."""
    if not isinstance(args, dict):
        return "input must be a JSON object"
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            return f"missing required field '{key}'"
    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            continue
        expected = _JSON_TYPES.get(spec.get("type", ""))
        if expected is None:
            continue
        if isinstance(value, bool) and spec.get("type") in ("integer", "number"):
            return f"field '{key}' must be {spec['type']}"
        if not isinstance(value, expected):
            return f"field '{key}' must be {spec['type']}"
        if "enum" in spec and value not in spec["enum"]:
            return f"field '{key}' must be one of {spec['enum']}"
    return None


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        # Keep a fixed order: the tool list is part of the cached prompt prefix.
        self._tools = {t.name: t for t in tools}

    def names(self) -> list[str]:
        return list(self._tools)

    def definitions(self) -> list[dict]:
        return [t.definition() for t in self._tools.values()]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def run(self, name: str, args: Any, ctx: ToolContext) -> tuple[str, bool]:
        """Run a tool. Returns (output, is_error)."""
        refused = self.prepare(name, args, ctx)
        if refused is not None:
            return refused
        return self.execute(name, args, ctx)

    def prepare(self, name: str, args: Any, ctx: ToolContext) -> tuple[str, bool] | None:
        """Check the input and ask the user where needed. None means it may run; otherwise
        (output, is_error) to report instead."""
        tool = self._tools.get(name)
        if tool is None:
            return f"Unknown tool '{name}'", True
        problem = validate_input(tool.input_schema, args)
        if problem:
            return json.dumps({"INVALID_JSON": json.dumps(args), "error": problem}), True
        if tool.approval is not None:
            desc = tool.approval(args, ctx)
            if desc and not ctx.approve(desc):
                return "The user declined this action. Ask them how to proceed.", True
        return None

    def execute(self, name: str, args: Any, ctx: ToolContext) -> tuple[str, bool]:
        """Run a tool that prepare() let through. Returns (output, is_error)."""
        tool = self._tools[name]
        try:
            out = tool.handler(args, ctx)
        except ToolError as e:
            return str(e), True
        except Exception as e:  # noqa: BLE001 - surface any failure to the model
            return f"{type(e).__name__}: {e}", True
        limit = ctx.config.max_tool_output
        if len(out) > limit:
            half = limit // 2
            out = (
                out[:half]
                + f"\n\n[... {len(out) - limit} characters truncated ...]\n\n"
                + out[-half:]
            )
        return out, False
