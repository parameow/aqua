"""Run shell commands on the user's machine."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time

from . import jobs, safe_folders
from .danger import DANGER_MARK, blocked, risky
from .base import Tool, ToolContext, ToolError

IS_WINDOWS = sys.platform == "win32"
SHELL_NAME = "PowerShell" if IS_WINDOWS else "bash"

# Commands that only read state. Run without asking when the command line has
# no redirection, pipes, substitution or chaining.
READ_ONLY = {
    "ls", "pwd", "cat", "head", "tail", "wc", "echo", "date", "whoami", "uname",
    "which", "file", "stat", "du", "df", "env", "printenv", "tree", "grep", "rg",
    "find", "sort", "uniq", "diff", "hostname", "id", "uptime", "ps",
    # Windows / PowerShell
    "dir", "type", "where", "ver", "systeminfo", "tasklist", "get-childitem", "gci",
    "get-content", "gc", "get-location", "gl", "get-item", "gi", "get-process", "gps",
    "get-command", "gcm", "select-string", "sls", "test-path", "resolve-path",
    "get-date", "get-volume", "get-computerinfo", "measure-object",
}
READ_ONLY_GIT = {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "blame"}
_UNSAFE_CHARS = re.compile(r"[;&|><`]|\$\(|\n")
_UNSAFE_FIND = {"-exec", "-execdir", "-delete", "-ok", "-okdir", "-fprint", "-fls"}


def is_read_only(command: str) -> bool:
    if _UNSAFE_CHARS.search(command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words:
        return False
    head = os.path.basename(words[0]).lower()
    if head.endswith(".exe"):
        head = head[:-4]
    if head == "git":
        return len(words) > 1 and words[1] in READ_ONLY_GIT
    if head == "find" and _UNSAFE_FIND & set(words):
        return False
    return head in READ_ONLY


def _workdir(args: dict, ctx: ToolContext) -> str:
    """The folder a command runs in: the chat's folder, or workdir (relative to the chat's folder)."""
    where = os.path.expanduser(args.get("workdir") or str(ctx.cwd))
    return os.path.join(str(ctx.cwd), where)


def _approval(args: dict, ctx: ToolContext) -> str | None:
    cmd = args["command"]
    if blocked(cmd):
        return None  # refused when it runs; no point asking
    where = _workdir(args, ctx)
    warnings = []
    why = risky(cmd)
    if why:
        warnings.append(f"Careful: this command {why}.")
    # A command can't be kept inside the safe folders, so one that obviously reaches outside
    # them asks first, even read-only ones (a guard rail, not a sandbox).
    places = safe_folders.outside(cmd, where, ctx.config)
    if places:
        warnings.append(safe_folders.warning(places))
    if warnings:
        # Asked even when approvals are switched off.
        return f"{DANGER_MARK}{' '.join(warnings)}\nRun shell command in {where}:\n  {cmd}"
    if is_read_only(cmd):
        return None
    return f"Run shell command in {where}:\n  {cmd}"


def _kill(proc: subprocess.Popen) -> None:
    """Stop a command and anything it started."""
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
        proc.wait(5)
    except (OSError, subprocess.SubprocessError):
        pass


def _pump(stream, sink: list[str], progress, lock: threading.Lock, mark: str = "") -> None:
    """Read a command's output line by line, keeping it and passing it on as it comes."""
    for line in iter(stream.readline, ""):
        with lock:
            sink.append(line)
        progress(mark + line)
    stream.close()


def _run(args: dict, ctx: ToolContext) -> str:
    why = blocked(args["command"])
    if why:
        raise ToolError(
            f"Blocked: this command {why}, so Skein never runs it, even with approvals off. "
            "Tell the user; if they really want it, they can run it themselves in a terminal."
        )
    timeout = int(args.get("timeout") or ctx.config.shell_timeout)
    workdir = _workdir(args, ctx)
    if not os.path.isdir(workdir):
        raise ToolError(f"workdir does not exist: {workdir}")
    background = bool(args.get("background"))
    if not background and jobs.never_ends(args["command"]):
        raise ToolError(
            "This command keeps running until it's stopped (a server or watcher), so it would hang here. "
            "Run it again with background=true, then check on it with the process tool."
        )
    if IS_WINDOWS:
        command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", args["command"]]
        shell = False
        extra: dict = {"creationflags": 0x08000000}  # no console window
    else:
        command, shell = args["command"], True
        extra = {"start_new_session": True}  # so a stop ends its children too
    def popen() -> subprocess.Popen:
        return subprocess.Popen(
            command,
            shell=shell,
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=dict(os.environ, PYTHONUNBUFFERED="1"),
            **extra,
        )

    if background:
        try:
            job = jobs.start(args["command"], workdir, popen, _kill)
        except OSError as e:
            raise ToolError(f"Couldn't start the command: {e}") from e
        # A moment for it to fail straight away (a typo, a port in use).
        end = time.monotonic() + 3
        while job.running and time.monotonic() < end:
            time.sleep(0.1)
        early = job.new_output().rstrip()
        state = "is running" if job.running else job.status()
        return (f"Started background job {job.id}; it {state}.\n"
                + (f"First output:\n{early[-4000:]}\n" if early else "")
                + "Check on it with the process tool (poll, log, wait, kill).")
    try:
        proc = popen()
    except OSError as e:
        raise ToolError(f"Couldn't start the command: {e}") from e
    out: list[str] = []
    err: list[str] = []
    lock = threading.Lock()
    readers = [
        threading.Thread(target=_pump, args=(proc.stdout, out, ctx.progress, lock), daemon=True),
        threading.Thread(target=_pump, args=(proc.stderr, err, ctx.progress, lock), daemon=True),
    ]
    for r in readers:
        r.start()
    started = time.monotonic()
    try:
        while proc.poll() is None:
            if ctx.cancelled():
                _kill(proc)
                raise KeyboardInterrupt
            if time.monotonic() - started > timeout:
                _kill(proc)
                for r in readers:
                    r.join(2)
                with lock:
                    partial = "".join(out)
                raise ToolError(f"Command timed out after {timeout}s.\n{partial}")
            time.sleep(0.05)
    except KeyboardInterrupt:
        _kill(proc)
        raise
    for r in readers:
        r.join(5)
    with lock:
        stdout, stderr = "".join(out), "".join(err)
    parts = []
    if stdout:
        parts.append(stdout.rstrip())
    if stderr:
        parts.append("[stderr]\n" + stderr.rstrip())
    parts.append(f"[exit code {proc.returncode}]")
    return "\n".join(parts)


shell_tool = Tool(
    name="run_shell",
    description=(
        f"Run a {SHELL_NAME} command on the user's machine and return stdout, stderr and the exit code. "
        "Use it to inspect the system, run programs, tests, git, package managers and scripts. "
        "Commands are non-interactive (stdin is closed): pass flags like -y, and don't start "
        "editors or pagers. Commands that change anything are shown to the user for approval first."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": f"The {SHELL_NAME} command line to run."},
            "workdir": {
                "type": "string",
                "description": "Directory to run in. Defaults to the directory Skein was started in.",
            },
            "timeout": {"type": "integer", "description": "Seconds before the command is killed."},
            "background": {
                "type": "boolean",
                "description": "Start it and return at once, for commands that keep running (servers, "
                               "watchers, long builds). Check on it with the process tool.",
            },
        },
        "required": ["command"],
    },
    handler=_run,
    approval=_approval,
)
