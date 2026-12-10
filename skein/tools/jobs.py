"""Commands that keep running in the background: dev servers, long builds, file watchers.

run_shell with background=true starts one and returns at once; the process tool checks on it,
reads its output, waits for it or stops it. Jobs belong to this Skein and stop when it quits.
Modelled on background processes in Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

import atexit
import re
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .base import Tool, ToolContext, ToolError

MAX_OUTPUT = 200_000      # characters kept per job (the newest)
MAX_JOBS = 20
KEEP_FINISHED = 30 * 60   # seconds a finished job stays listed
MAX_WAIT = 600

# Commands that never finish on their own: run them in the background instead.
_SERVER = re.compile(
    r"(?:^|[;&|]\s*)(?:"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:dev|start|serve|watch)\b"
    r"|npx\s+(?:vite|next\s+dev|nodemon|serve|http-server)\b|vite(?:\s|$)|next\s+dev\b|nodemon\b"
    r"|docker[\s-]compose\s+up\b(?![^;&|]*\s-d\b)|docker\s+compose\s+up\b(?![^;&|]*\s-d\b)"
    r"|uvicorn\b|gunicorn\b|flask\s+run\b|python3?\s+-m\s+http\.server\b|php\s+-S\b|rails\s+s(?:erver)?\b"
    r"|jupyter\s+(?:lab|notebook)\b|ollama\s+serve\b|hugo\s+server\b|jekyll\s+serve\b|tail\s+(?:-n\s*\d+\s+)?-[a-zA-Z]*[fF]\b"
    r")"
)


def never_ends(command: str) -> bool:
    return bool(_SERVER.search(command.strip()))


@dataclass
class Job:
    id: str
    command: str
    workdir: str
    proc: subprocess.Popen
    started: float = field(default_factory=time.time)
    ended: float = 0.0
    output: str = ""
    dropped: int = 0      # characters cut from the front
    read_to: int = 0      # how far "poll" has shown (counting dropped characters)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, text: str) -> None:
        with self.lock:
            self.output += text
            if len(self.output) > MAX_OUTPUT:
                cut = len(self.output) - MAX_OUTPUT
                self.output = self.output[cut:]
                self.dropped += cut

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    def status(self) -> str:
        if self.running:
            return f"running for {_ago(time.time() - self.started)}"
        return f"finished with exit code {self.proc.returncode} after {_ago((self.ended or time.time()) - self.started)}"

    def new_output(self) -> str:
        with self.lock:
            start = max(self.read_to - self.dropped, 0)
            text = self.output[start:]
            self.read_to = self.dropped + len(self.output)
        return text

    def tail(self, lines: int) -> str:
        with self.lock:
            return "\n".join(self.output.splitlines()[-lines:])


def _ago(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    return f"{s // 3600}h {s % 3600 // 60}m"


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def _prune() -> None:
    now = time.time()
    for jid, job in list(_jobs.items()):
        if not job.running:
            job.ended = job.ended or now
            if now - job.ended > KEEP_FINISHED:
                del _jobs[jid]


def start(command: str, workdir: str, popen, kill) -> Job:
    """Start a job. popen() returns the process; kill(proc) stops it and its children."""
    with _lock:
        _prune()
        if sum(j.running for j in _jobs.values()) >= MAX_JOBS:
            raise ToolError(f"{MAX_JOBS} background jobs are running already. Stop some with the process tool.")
        proc = popen()
        job = Job(id=secrets.token_hex(3), command=command, workdir=workdir, proc=proc)
        job.kill = kill  # type: ignore[attr-defined]
        _jobs[job.id] = job

    def pump(stream, mark: str) -> None:
        for line in iter(stream.readline, ""):
            job.add(mark + line)
        stream.close()

    def watch() -> None:
        proc.wait()
        job.ended = time.time()

    threading.Thread(target=pump, args=(proc.stdout, ""), daemon=True).start()
    threading.Thread(target=pump, args=(proc.stderr, ""), daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    return job


def find(job_id: str) -> Job:
    job_id = (job_id or "").strip()
    with _lock:
        if job_id in _jobs:
            return _jobs[job_id]
        hits = [j for jid, j in _jobs.items() if job_id and jid.startswith(job_id)]
    if len(hits) == 1:
        return hits[0]
    raise ToolError(f"No background job '{job_id}'. Use action 'list' to see them.")


def stop_all() -> None:
    for job in list(_jobs.values()):
        if job.running:
            job.kill(job.proc)  # type: ignore[attr-defined]


atexit.register(stop_all)


def _process(args: dict, ctx: ToolContext) -> str:
    action = args["action"]
    if action == "list":
        with _lock:
            _prune()
            jobs = list(_jobs.values())
        if not jobs:
            return "No background jobs."
        return "\n".join(f"{j.id}  {j.status()}  in {j.workdir}\n    {j.command}" for j in jobs)
    job = find(str(args.get("id") or ""))
    if action == "poll":
        new = job.new_output()
        return f"Job {job.id} is {job.status()}.\n" + (f"New output:\n{new.rstrip()}" if new.strip() else "No new output.")
    if action == "log":
        lines = max(1, min(int(args.get("lines") or 200), 2000))
        return f"Job {job.id} is {job.status()}. Last {lines} lines:\n{job.tail(lines)}"
    if action == "wait":
        limit = max(1, min(int(args.get("timeout") or 60), MAX_WAIT))
        end = time.monotonic() + limit
        while job.running and time.monotonic() < end:
            if ctx.cancelled():
                raise KeyboardInterrupt
            time.sleep(0.2)
        new = job.new_output()
        head = f"Job {job.id} {job.status()}." if not job.running else f"Still running after {limit}s."
        return head + (f"\nOutput since last check:\n{new.rstrip()[-20000:]}" if new.strip() else "")
    if action == "kill":
        if not job.running:
            return f"Job {job.id} had already {job.status()}."
        job.kill(job.proc)  # type: ignore[attr-defined]
        job.ended = time.time()
        return f"Stopped job {job.id}."
    raise ToolError("action must be list, poll, log, wait or kill")


process_tool = Tool(
    name="process",
    description=(
        "Check on commands you started with run_shell background=true. 'list' shows them; 'poll' "
        "gives the status and any output since you last looked; 'log' the last lines (default 200); "
        "'wait' blocks until the job ends or the timeout passes (default 60s, at most 600); 'kill' "
        "stops it. Stop servers you started once they're no longer needed."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "poll", "log", "wait", "kill"]},
            "id": {"type": "string", "description": "The job id (the start of it is enough)."},
            "lines": {"type": "integer", "description": "For log: how many lines."},
            "timeout": {"type": "integer", "description": "For wait: seconds to wait at most."},
        },
        "required": ["action"],
    },
    handler=_process,
)
