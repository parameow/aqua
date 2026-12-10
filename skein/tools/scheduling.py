"""schedule: let Skein set up tasks that run later or on repeat."""

from __future__ import annotations

import datetime as dt

from ..schedule import ScheduleStore, describe, describe_target
from .base import Tool, ToolContext, ToolError


def _where(ctx: ToolContext, send_to: str) -> str:
    send_to = (send_to or "here").strip().lower()
    origin = ctx.origin or "app"
    if send_to == "here":
        return origin if origin.startswith(("telegram:", "discord:")) else "app"
    if send_to in ("app", "telegram", "discord"):
        if send_to != "app" and origin.startswith(send_to + ":"):
            return origin
        return send_to
    raise ToolError("send_to must be here, app, telegram or discord")


def _line(job: dict) -> str:
    nxt = job.get("next_run")
    when = dt.datetime.fromisoformat(nxt).strftime("%a %d %b %H:%M") if nxt else "not scheduled"
    state = "" if job.get("enabled") else " (paused)"
    return (f"- [{job['id']}] {job['name']}: {describe(job['spec'])}, to {describe_target(job['deliver'])}"
            f"{state}. Next: {when}.")


def _handler(args: dict, ctx: ToolContext) -> str:
    store = ScheduleStore(ctx.config.home)
    action = args.get("action")
    try:
        if action == "create":
            job = store.add(args.get("name") or "", args.get("task") or "", args.get("when") or "",
                            _where(ctx, args.get("send_to") or "here"))
            nxt = dt.datetime.fromisoformat(job["next_run"]).strftime("%a %d %b at %H:%M") if job["next_run"] else "?"
            return (f"Scheduled [{job['id']}] {job['name']}: {describe(job['spec'])}. First run {nxt}. "
                    f"Results go to {describe_target(job['deliver'])}. The user can see and change it in "
                    f"the Scheduled panel of the app.")
        if action == "list":
            jobs = store.list()
            return "\n".join(_line(j) for j in jobs) if jobs else "No scheduled tasks."
        job_id = str(args.get("id") or "").strip()
        if not job_id:
            raise ToolError(f"{action} needs the task's id (see action list)")
        if action == "delete":
            if not store.delete(job_id):
                raise ToolError(f"No scheduled task {job_id}")
            return f"Deleted {job_id}."
        if action in ("pause", "resume"):
            job = store.update(job_id, enabled=action == "resume")
            if job is None:
                raise ToolError(f"No scheduled task {job_id}")
            return ("Paused. " if action == "pause" else "Resumed. ") + _line(job)
        if action == "change":
            changes = {k: args[k] for k in ("when",) if args.get(k)}
            if args.get("task"):
                changes["prompt"] = args["task"]
            if args.get("name"):
                changes["name"] = args["name"]
            if args.get("send_to"):
                changes["deliver"] = _where(ctx, args["send_to"])
            job = store.update(job_id, **changes)
            if job is None:
                raise ToolError(f"No scheduled task {job_id}")
            return "Changed. " + _line(job)
    except ValueError as e:
        raise ToolError(str(e)) from e
    raise ToolError("action must be create, list, change, pause, resume or delete")


schedule_tool = Tool(
    name="schedule",
    description=(
        "Create and manage scheduled tasks: work you do later or repeatedly, such as reminders, daily "
        "summaries or regular checks. Each run starts a fresh chat whose only instructions are `task`, so "
        "make it complete and self-contained (what to do, where, and what to report). Runs can't ask the "
        "user for approval, so anything that needs it is skipped unless the user lets Skein act without "
        "asking. `when` is plain English in local time: 'every day at 8am', 'weekdays at 9:00', "
        "'every 2 hours', 'every monday at 18:30', 'mon,wed,fri at 7pm', 'in 20 minutes', "
        "'tomorrow at 9am', '2026-12-24 at 09:00'. For a reminder, the task can simply be "
        "'Remind the user to …'."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["create", "list", "change", "pause", "resume", "delete"]},
            "name": {"type": "string", "description": "A short name, e.g. 'Morning news'."},
            "task": {"type": "string", "description": "Complete instructions for each run."},
            "when": {"type": "string", "description": "When to run, in plain English (see above)."},
            "send_to": {"type": "string", "enum": ["here", "app", "telegram", "discord"],
                        "description": "Where results go. 'here' (default): this conversation."},
            "id": {"type": "string", "description": "The task's id, for change, pause, resume and delete."},
        },
        "required": ["action"],
    },
    handler=_handler,
)
