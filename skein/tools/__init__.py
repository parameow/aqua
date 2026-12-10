from __future__ import annotations

from ..memory import MemoryStore
from ..skills import SkillStore
from .ask import ask_tool
from .base import Tool, ToolContext, ToolError, ToolRegistry, validate_input
from .delegate import delegate_tool
from .files import FILE_TOOLS
from .jobs import process_tool
from .learning import memory_tool, skill_manage_tool, skill_view_tool
from .recall import recall_tool
from .scheduling import schedule_tool
from .shell import shell_tool
from .todo import todo_tool

# Groups of tools you can switch off in Settings (Config.disabled_tools). "web" is the
# server-side search and fetch.
TOOL_GROUPS = {
    "plan": "Keep a checklist and ask you questions",
    "shell": "Run commands",
    "files": "Read and change files",
    "web": "Search and read the web",
    "memory": "Remember things about you",
    "skills": "Learn and use skills",
    "team": "Hand work to helper agents",
    "schedule": "Schedule tasks",
    "recall": "Search past chats",
}

__all__ = [
    "Tool", "ToolContext", "ToolError", "ToolRegistry", "validate_input",
    "build_registry", "server_tools", "TOOL_GROUPS",
]


def build_registry(memory: MemoryStore, skills: SkillStore, disabled: list | None = None) -> ToolRegistry:
    off = set(disabled or [])
    groups = [
        ("plan", [todo_tool, ask_tool]),
        ("shell", [shell_tool, process_tool]),
        ("files", FILE_TOOLS),
        ("memory", [memory_tool(memory)]),
        ("skills", [skill_view_tool(skills), skill_manage_tool(skills)]),
        ("team", [delegate_tool]),
        ("schedule", [schedule_tool]),
        ("recall", [recall_tool]),
    ]
    return ToolRegistry([tool for group, tools in groups if group not in off for tool in tools])


def server_tools(web: bool) -> list[dict]:
    """Tools Anthropic runs server-side: no handler needed on our end."""
    if not web:
        return []
    return [
        {"type": "web_search_20260318", "name": "web_search"},
        {"type": "web_fetch_20260318", "name": "web_fetch"},
    ]
