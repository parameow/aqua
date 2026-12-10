"""What Skein does while you're not looking: the Telegram and Discord connections, and
scheduled tasks. The app window runs it; so does `skein gateway` (without a window).
Only one copy runs at a time (a lock file in ~/.skein)."""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from .config import Config
from .gateway import Gateway, GatewayStore, acquire_lock
from .schedule import Scheduler, ScheduleStore, describe, describe_target

# Names the app and the chat commands use themselves: your own commands can't take them.
RESERVED_COMMANDS = {
    "new", "team", "memory", "skills", "export", "folder", "model", "retry", "theme", "settings",
    "scheduled", "stop", "status", "help", "start", "personality", "connections",
    "undo", "title", "usage", "sethome", "doctor",
}


class HeadlessUI:
    """The UI of a scheduled run: nobody is watching, so it collects the reply and can't ask."""

    def __init__(self, config: Config, origin: str):
        self.config = config
        self.origin = origin
        self.surface = "chat" if origin.startswith(("telegram", "discord")) else "app"
        self.headless = True  # nobody is watching: no questions, no background reviews
        self.parts: list[str] = []
        self.notices: list[str] = []
        self.skipped: list[str] = []

    def cancelled(self) -> bool:
        return False

    def text(self, delta: str) -> None:
        self.parts.append(delta)

    def thinking(self, delta: str) -> None:
        pass

    def block_end(self) -> None:
        self.parts.append("\n\n")

    def tool_call(self, name: str, args: dict) -> None:
        self.parts = []  # only the reply after the last step is the answer

    def tool_progress(self, text: str) -> None:
        pass

    def tool_result(self, name: str, output: str, is_error: bool) -> None:
        pass

    def server_tool(self, name: str, args: dict) -> None:
        pass

    def notice(self, message: str) -> None:
        self.notices.append(message)

    def approve(self, description: str) -> bool:
        self.skipped.append(description.splitlines()[0][:200])
        return False

    def reply(self) -> str:
        return "".join(self.parts).strip()


class Background:
    def __init__(
        self,
        config: Config,
        emit: Callable[..., None] | None = None,
        agent_factory: Callable[[Any, Any], Any] | None = None,
        adapter_classes: dict | None = None,
    ):
        self.config = config
        self.emit = emit or (lambda *_a, **_k: None)
        self.gateway = Gateway(config, self.emit, agent_factory=agent_factory, store=GatewayStore(config.home))
        if adapter_classes:
            self.gateway.adapter_classes = dict(adapter_classes)
        self.schedules = ScheduleStore(config.home)
        self.scheduler = Scheduler(self.schedules, self.run_job)
        self.lock = None
        self.active = False

    def start(self) -> bool:
        """Start the connections and the scheduler. False when another copy of Skein runs them."""
        if self.active:
            return True
        self.lock = acquire_lock(self.config.home)
        if self.lock is None:
            return False
        self.active = True
        self.gateway.start()
        self.scheduler.start()
        return True

    def stop(self) -> None:
        self.scheduler.stop()
        self.gateway.stop()
        if self.lock is not None:
            self.lock.close()
            self.lock = None
        self.active = False

    # -- scheduled runs ---------------------------------------------------------------

    def run_job(self, job: dict) -> None:
        if job.get("kind") == "summary":
            self._run_summary(job)
            return
        target = job.get("deliver") or "app"
        ui = HeadlessUI(self.config, target)
        agent = self.gateway.make_agent(None, ui)
        agent.session.source = "schedule"
        agent.session.title = job["name"][:80]  # the chat list marks it with a clock
        where = describe_target(target)
        can_act = self.config.approvals == "auto"
        note = (
            f'This is your scheduled task "{job["name"]}" ({describe(job["spec"])}). The user isn\'t '
            f"watching: your final reply is sent to them in {where}, so make it the complete answer. "
            + ("" if can_act else "Nobody can approve commands or file changes during this run, so do "
               "only what doesn't need approval, and say what you couldn't do.")
        )
        status = "Done"
        try:
            agent.run(job["prompt"], notes=[note])
            text = ui.reply()
        except Exception as e:  # noqa: BLE001 - report it with the task
            from .errors import friendly_error

            explained = friendly_error(e, self.config.active_model)
            text = explained[0] if explained else f"Something went wrong: {type(e).__name__}: {e}"
            status = "Failed: " + text[:200]
        if ui.skipped:
            text += "\n\n(Skipped because it needed your OK: " + "; ".join(ui.skipped[:3]) + ")"
        if not text:
            text = " ".join(ui.notices) or "(No reply.)"
        self._deliver(job, text, status, agent.session.id)

    def _run_summary(self, job: dict) -> None:
        from . import digest
        from .session import Session

        status = "Done"
        since = None
        if job.get("last_run"):
            try:
                since = dt.datetime.fromisoformat(job["last_run"])
            except ValueError:
                since = None
        try:
            pending = self.gateway.store.public().get("pending", [])
            text = digest.build(self.config, self.schedules.list(), pending, since=since)
        except Exception as e:  # noqa: BLE001 - report it with the task
            text, status = f"Couldn't put the summary together: {e}", f"Failed: {e}"[:200]
        session = Session(self.config)
        session.source, session.title = "schedule", job["name"][:80]
        session.messages = [{"role": "user", "content": job["name"]},
                            {"role": "assistant", "content": [{"type": "text", "text": text}]}]
        session.save()
        self._deliver(job, text, status, session.id)

    def _deliver(self, job: dict, text: str, status: str, session_id: str) -> None:
        """Send a finished run's result where it goes, and note the run."""
        target = job.get("deliver") or "app"
        where = describe_target(target)
        sent = True
        if target.startswith(("telegram", "discord")):
            sent = self.gateway.send_to(target, f"⏰ {job['name']}\n\n{text}")
            if not sent and status == "Done":
                status = f"Done, but {where} wasn't connected, so the result is only in the app."
        self.scheduler.finished(job["id"])
        self.schedules.update(job["id"], last_run=dt.datetime.now().replace(microsecond=0).isoformat(),
                              last_status=status, last_session=session_id, runs=int(job.get("runs") or 0) + 1)
        self.emit("scheduled", id=job["id"], name=job["name"], text=text[:600], session=session_id,
                  ok=status.startswith("Done"), in_app=not sent or not target.startswith(("telegram", "discord")))

    def schedules_public(self) -> list[dict]:
        out = []
        for job in self.schedules.list():
            out.append({
                "id": job["id"], "name": job["name"], "prompt": job["prompt"], "when": job["when"],
                "describe": describe(job["spec"]), "deliver": job["deliver"],
                "deliver_label": describe_target(job["deliver"]), "enabled": job.get("enabled", True),
                "next_run": job.get("next_run"), "last_run": job.get("last_run"),
                "last_status": job.get("last_status", ""), "last_session": job.get("last_session", ""),
                "running": job["id"] in self.scheduler.running,
                "kind": job.get("kind", ""),
            })
        return out
