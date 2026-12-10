"""Read, write, edit and search files."""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from .base import Tool, ToolContext, ToolError

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


def _resolve(path: str, ctx: ToolContext) -> Path:
    p = Path(os.path.expanduser(path))
    if not p.is_absolute():
        p = Path(ctx.cwd) / p
    return p.resolve()


# --- read_file -------------------------------------------------------------

def _read(args: dict, ctx: ToolContext) -> str:
    path = _resolve(args["path"], ctx)
    if not path.exists():
        raise ToolError(f"File not found: {path}")
    if path.is_dir():
        raise ToolError(f"{path} is a directory; use list_files")
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        raise ToolError(f"{path} looks like a binary file ({len(data)} bytes)")
    lines = data.decode("utf-8", errors="replace").splitlines()
    start = max(int(args.get("offset") or 1), 1)
    limit = int(args.get("limit") or 2000)
    chunk = lines[start - 1 : start - 1 + limit]
    width = len(str(start + len(chunk)))
    body = "\n".join(f"{i:>{width}}\t{line}" for i, line in enumerate(chunk, start))
    end = start + len(chunk) - 1
    note = f"[{path}: lines {start}-{end} of {len(lines)}]"
    return f"{note}\n{body}" if body else f"{note}\n(empty)"


read_file_tool = Tool(
    name="read_file",
    description=(
        "Read a text file and return its lines numbered. Use offset and limit for large files. "
        "Read a file before editing it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute path, or relative to the working directory."},
            "offset": {"type": "integer", "description": "First line to return, from 1."},
            "limit": {"type": "integer", "description": "Maximum number of lines (default 2000)."},
        },
        "required": ["path"],
    },
    handler=_read,
)


# --- write_file ------------------------------------------------------------

def _write_approval(args: dict, ctx: ToolContext) -> str | None:
    path = _resolve(args["path"], ctx)
    verb = "Overwrite" if path.exists() else "Create"
    return f"{verb} file {path} ({len(args['content'])} characters)"


def _write(args: dict, ctx: ToolContext) -> str:
    path = _resolve(args["path"], ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(args["content"], encoding="utf-8")
    return f"Wrote {len(args['content'])} characters to {path}"


write_file_tool = Tool(
    name="write_file",
    description=(
        "Create a file, or replace an existing file's whole contents. For small changes to an "
        "existing file, use edit_file instead."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute path, or relative to the working directory."},
            "content": {"type": "string", "description": "The complete new file contents."},
        },
        "required": ["path", "content"],
    },
    handler=_write,
    approval=_write_approval,
)


# --- edit_file -------------------------------------------------------------

def _edit_approval(args: dict, ctx: ToolContext) -> str | None:
    path = _resolve(args["path"], ctx)
    old = args["old_text"].strip().splitlines() or [""]
    new = args["new_text"].strip().splitlines() or [""]
    preview = "\n".join(["  - " + l for l in old[:8]] + ["  + " + l for l in new[:8]])
    return f"Edit file {path}:\n{preview}"


def _edit(args: dict, ctx: ToolContext) -> str:
    path = _resolve(args["path"], ctx)
    if not path.exists():
        raise ToolError(f"File not found: {path}")
    text = path.read_text(encoding="utf-8")
    old, new = args["old_text"], args["new_text"]
    if old == "":
        raise ToolError("old_text is empty; use write_file to create a file")
    count = text.count(old)
    if count == 0:
        raise ToolError("old_text was not found in the file. Read the file again and copy the text exactly.")
    if count > 1 and not args.get("replace_all"):
        raise ToolError(
            f"old_text occurs {count} times. Add surrounding lines to make it unique, or set replace_all."
        )
    path.write_text(text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1), encoding="utf-8")
    return f"Edited {path} ({count if args.get('replace_all') else 1} replacement(s))"


edit_file_tool = Tool(
    name="edit_file",
    description=(
        "Replace exact text in a file. old_text must match the file exactly (including whitespace) "
        "and occur once, unless replace_all is true."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "old_text": {"type": "string", "description": "Exact text to replace."},
            "new_text": {"type": "string", "description": "Replacement text."},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence."},
        },
        "required": ["path", "old_text", "new_text"],
    },
    handler=_edit,
    approval=_edit_approval,
)


# --- list_files ------------------------------------------------------------

def _walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _list(args: dict, ctx: ToolContext) -> str:
    root = _resolve(args.get("path") or ".", ctx)
    if not root.is_dir():
        raise ToolError(f"Not a directory: {root}")
    pattern = args.get("pattern")
    limit = 500
    out = []
    for p in _walk(root):
        rel = p.relative_to(root).as_posix()
        if pattern and not (fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(p.name, pattern)):
            continue
        out.append(rel)
        if len(out) >= limit:
            out.append(f"[stopped at {limit} files]")
            break
    return f"[{root}]\n" + ("\n".join(out) if out else "(no matching files)")


list_files_tool = Tool(
    name="list_files",
    description=(
        "List files under a directory recursively (skipping .git, node_modules, virtualenvs). "
        "Optionally filter with a glob such as '*.py' or 'src/**/*.ts'."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Directory (default: working directory)."},
            "pattern": {"type": "string", "description": "Glob filter on the relative path or file name."},
        },
        "required": [],
    },
    handler=_list,
)


# --- search_files ----------------------------------------------------------

def _search(args: dict, ctx: ToolContext) -> str:
    root = _resolve(args.get("path") or ".", ctx)
    try:
        rx = re.compile(args["regex"], 0 if args.get("case_sensitive") else re.IGNORECASE)
    except re.error as e:
        raise ToolError(f"Invalid regex: {e}") from e
    glob = args.get("glob")
    files = [root] if root.is_file() else _walk(root)
    hits = []
    for p in files:
        if glob and not fnmatch.fnmatch(p.name, glob):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    if rx.search(line):
                        rel = p.relative_to(root).as_posix() if p != root else p.name
                        hits.append(f"{rel}:{n}: {line.rstrip()[:300]}")
                        if len(hits) >= 200:
                            return "\n".join(hits) + "\n[stopped at 200 matches]"
        except (UnicodeDecodeError, OSError):
            continue
    return "\n".join(hits) if hits else "No matches."


search_files_tool = Tool(
    name="search_files",
    description="Search file contents under a directory with a regular expression. Returns path:line: text.",
    input_schema={
        "type": "object",
        "properties": {
            "regex": {"type": "string", "description": "Python regular expression."},
            "path": {"type": "string", "description": "File or directory (default: working directory)."},
            "glob": {"type": "string", "description": "Only search files whose name matches, e.g. '*.py'."},
            "case_sensitive": {"type": "boolean"},
        },
        "required": ["regex"],
    },
    handler=_search,
)

FILE_TOOLS = [read_file_tool, write_file_tool, edit_file_tool, list_files_tool, search_files_tool]
