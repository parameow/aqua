from __future__ import annotations

from ..memory import MemoryStore
from ..skills import SkillStore
from .base import Tool, ToolContext, ToolError, ToolRegistry, validate_input
from .delegate import delegate_tool
from .files import FILE_TOOLS
from .learning import memory_tool, skill_manage_tool, skill_view_tool
from .shell import shell_tool

__all__ = [
    "Tool", "ToolContext", "ToolError", "ToolRegistry", "validate_input",
    "build_registry", "server_tools",
]


def build_registry(memory: MemoryStore, skills: SkillStore) -> ToolRegistry:
    return ToolRegistry(
        [
            shell_tool,
            *FILE_TOOLS,
            memory_tool(memory),
            skill_view_tool(skills),
            skill_manage_tool(skills),
            delegate_tool,
        ]
    )


def server_tools(web: bool) -> list[dict]:
    """Tools Anthropic runs server-side: no handler needed on our end."""
    if not web:
        return []
    return [
        {"type": "web_search_20260318", "name": "web_search"},
        {"type": "web_fetch_20260318", "name": "web_fetch"},
    ]
