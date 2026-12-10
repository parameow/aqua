"""Scheduled tasks: things Skein does later or on repeat ("every weekday at 8am, summarise the
news"). Kept in ~/.skein/schedules.json. Each run starts a fresh chat with the task's
instructions, and the reply goes to the app, Telegram or Discord.

When you can write ("when" text, in your computer's local time):
    every 30 minutes · every 2 hours · every day at 8am · daily 18:30 · weekdays at 9:00
    weekends at 10am · every monday at 9am · mon,wed,fri at 7pm · in 20 minutes
    tomorrow at 9am · today at 17:00 · at 5pm · 2026-12-24 at 09:00
"""

from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import threading
from pathlib import Path
from typing import Callable

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MIN_INTERVAL = 5 * 60
CATCH_UP = 6 * 3600  # a run missed while Skein was closed still happens if it's this recent
MAX_JOBS = 100
SUMMARY_PROMPT = "What ran, what it cost and what needs you, from Skein's own records (no model, so it's free)."

_TIME = r"(?:(noon|midday|midnight)|(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?)"
_UNITS = {"m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60, "h": 3600, "hr": 3600, "hrs": 3600,
          "hour": 3600, "hours": 3600, "d": 86400, "day": 86400, "days": 86400, "week": 604800, "weeks": 604800}


def _clock(m: re.Match, offset: int = 0) -> tuple[int, int]:
    word, hour, minute, ampm = m.group(offset + 1), m.group(offset + 2), m.group(offset + 3), m.group(offset + 4)
    if word:
        return (0, 0) if word == "midnight" else (12, 0)
    h, mi = int(hour), int(minute or 0)
    if ampm:
        if not 1 <= h <= 12:
            raise ValueError("Use a time like 8am or 20:30.")
        h = h % 12 + (12 if ampm.startswith("p") else 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError("That time doesn't exist. Use a time like 8am or 20:30.")
    return h, mi


def parse_when(text: str, now: dt.datetime | None = None) -> dict:
    """Turn "every weekday at 8am" into a schedule. Raises ValueError with a hint."""
    now = now or dt.datetime.now()
    t = " ".join(str(text or "").lower().replace(",", " , ").split())
    t = re.sub(r"\s*,\s*", ",", t).strip(" .")
    if not t:
        raise ValueError("Say when, e.g. \"every day at 8am\".")

    m = re.fullmatch(r"(?:every|each)\s+(?:(\d+)\s*)?(m|mins?|minutes?|h|hrs?|hours?|d|days?|weeks?)", t)
    if m and not (m.group(1) is None and m.group(2).startswith("d")):
        seconds = int(m.group(1) or 1) * _UNITS[m.group(2)]
        if seconds < MIN_INTERVAL:
            raise ValueError("The shortest repeat is every 5 minutes.")
        return {"kind": "interval", "seconds": seconds, "anchor": now.replace(microsecond=0).isoformat()}
    if t in ("hourly", "every hour"):
        return {"kind": "interval", "seconds": 3600, "anchor": now.replace(microsecond=0).isoformat()}

    m = re.fullmatch(r"in\s+(\d+)\s*(m|mins?|minutes?|h|hrs?|hours?|d|days?|weeks?)", t)
    if m:
        at = now + dt.timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2)])
        return {"kind": "once", "at": at.replace(microsecond=0).isoformat()}

    m = re.fullmatch(r"(?:(?:on\s+)?(today|tomorrow|\d{4}-\d{2}-\d{2})\s+)?(?:at\s+)?" + _TIME
                     + r"(?:\s+(today|tomorrow))?", t)
    if m and (m.group(1) or m.group(6) or t.startswith("at ")):
        h, mi = _clock(m, 1)
        day = m.group(1) or m.group(6)
        if day == "tomorrow":
            date = now.date() + dt.timedelta(days=1)
        elif day and day != "today":
            try:
                date = dt.date.fromisoformat(day)
            except ValueError:
                raise ValueError("Write dates like 2026-12-24.") from None
        else:
            date = now.date()
        at = dt.datetime.combine(date, dt.time(h, mi))
        if at <= now:
            if day:
                raise ValueError("That time has already passed.")
            at += dt.timedelta(days=1)  # "at 5pm" after 5pm means tomorrow
        return {"kind": "once", "at": at.isoformat()}

    days_part = r"(every\s+day|daily|each\s+day|every\s+weekday|weekdays|on\s+weekdays|every\s+weekend|weekends|on\s+weekends|(?:every\s+|on\s+|weekly\s+on\s+)?(?:(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*s?,?)+)"
    m = re.fullmatch(days_part + r"\s+(?:at\s+)?" + _TIME, t) or re.fullmatch(
        r"(?:at\s+)?" + _TIME + r"\s+" + days_part, t)
    if m:
        if m.re.pattern.startswith(days_part):
            spec_days, clock = m.group(1), _clock(m, 1)
        else:
            spec_days, clock = m.group(5), _clock(m, 0)
        return {"kind": "days", "days": _days(spec_days), "hour": clock[0], "minute": clock[1]}
    raise ValueError("I didn't understand that. Try \"every day at 8am\", \"weekdays at 9:00\", "
                     "\"every 2 hours\", \"every monday at 18:30\" or \"tomorrow at 9am\".")


def _days(text: str) -> list[int]:
    text = re.sub(r"^(every|each|on|weekly\s+on)\s+", "", text.strip())
    if text in ("day", "daily") or text.endswith("day") and text.split()[-1] == "day":
        return list(range(7))
    if "weekday" in text:
        return [0, 1, 2, 3, 4]
    if "weekend" in text:
        return [5, 6]
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        idx = next((i for i, d in enumerate(DAYS) if part.startswith(d)), None)
        if idx is None:
            raise ValueError(f"I don't know the day \"{part}\".")
        if idx not in out:
            out.append(idx)
    if not out:
        raise ValueError("Say which days, e.g. \"every monday at 9am\".")
    return sorted(out)


def next_run(spec: dict, after: dt.datetime) -> dt.datetime | None:
    """The first time this schedule fires after `after` (None: never again)."""
    kind = spec.get("kind")
    if kind == "once":
        at = dt.datetime.fromisoformat(spec["at"])
        return at if at > after else None
    if kind == "interval":
        anchor = dt.datetime.fromisoformat(spec["anchor"])
        step = int(spec["seconds"])
        if anchor > after:
            return anchor
        n = int((after - anchor).total_seconds() // step) + 1
        return anchor + dt.timedelta(seconds=n * step)
    if kind == "days":
        days = spec.get("days") or list(range(7))
        for i in range(8):
            day = after.date() + dt.timedelta(days=i)
            if day.weekday() not in days:
                continue
            at = dt.datetime.combine(day, dt.time(int(spec["hour"]), int(spec["minute"])))
            if at > after:
                return at
    return None


def _clock_text(h: int, m: int) -> str:
    suffix = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{':%02d' % m if m else ''}{suffix}"


def describe(spec: dict) -> str:
    kind = spec.get("kind")
    if kind == "once":
        at = dt.datetime.fromisoformat(spec["at"])
        return f"once, {at.strftime('%a %d %b')} at {_clock_text(at.hour, at.minute)}"
    if kind == "interval":
        s = int(spec["seconds"])
        for unit, size in (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60)):
            if s % size == 0:
                n = s // size
                return f"every {unit}" if n == 1 else f"every {n} {unit}s"
    if kind == "days":
        days = spec.get("days") or []
        when = _clock_text(int(spec["hour"]), int(spec["minute"]))
        if len(days) == 7:
            return f"every day at {when}"
        if days == [0, 1, 2, 3, 4]:
            return f"weekdays at {when}"
        if days == [5, 6]:
            return f"weekends at {when}"
        return f"{', '.join(DAY_NAMES[d] + 's' for d in days)} at {when}"
    return "unknown"


def describe_target(deliver: str) -> str:
    platform = deliver.partition(":")[0]
    return {"telegram": "Telegram", "discord": "Discord"}.get(platform, "the app")


class ScheduleStore:
    def __init__(self, home: Path):
        self.path = home / "schedules.json"
        self._lock = threading.RLock()

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _write(self, jobs: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def list(self) -> list[dict]:
        with self._lock:
            return self._read()

    def get(self, job_id: str) -> dict | None:
        return next((j for j in self.list() if j.get("id") == job_id), None)

    def add(self, name: str, prompt: str, when: str, deliver: str = "app",
            now: dt.datetime | None = None, kind: str = "") -> dict:
        """kind "summary" is the daily summary (see digest.py): Skein writes it from its own
        records, without asking a model, so its prompt is only a description."""
        name = " ".join(str(name or "").split())[:80]
        prompt = str(prompt or "").strip()[:4000]
        if kind == "summary":
            name, prompt = name or "Daily summary", prompt or SUMMARY_PROMPT
        elif kind:
            raise ValueError("unknown kind of scheduled task")
        if not prompt:
            raise ValueError("Say what Skein should do.")
        now = now or dt.datetime.now()
        spec = parse_when(when, now)
        first = next_run(spec, now - dt.timedelta(seconds=1)) if spec["kind"] == "once" else next_run(spec, now)
        job = {
            "id": secrets.token_hex(4), "name": name or prompt.splitlines()[0][:60], "prompt": prompt,
            "when": str(when).strip(), "spec": spec, "deliver": deliver or "app", "enabled": True,
            "created": now.replace(microsecond=0).isoformat(),
            "next_run": first.isoformat() if first else None,
            "last_run": None, "last_status": "", "last_session": "", "runs": 0,
            **({"kind": kind} if kind else {}),
        }
        with self._lock:
            jobs = self._read()
            if len(jobs) >= MAX_JOBS:
                raise ValueError(f"There are already {MAX_JOBS} scheduled tasks. Delete some first.")
            jobs.append(job)
            self._write(jobs)
        return job

    def update(self, job_id: str, **changes) -> dict | None:
        with self._lock:
            jobs = self._read()
            job = next((j for j in jobs if j.get("id") == job_id), None)
            if job is None:
                return None
            now = dt.datetime.now()
            if "when" in changes:
                spec = parse_when(changes["when"], now)
                job["spec"] = spec
                job["when"] = str(changes.pop("when")).strip()
                nxt = next_run(spec, now)
                job["next_run"] = nxt.isoformat() if nxt else None
            if "prompt" in changes and not str(changes["prompt"]).strip():
                raise ValueError("Say what Skein should do.")
            if changes.get("enabled") is True and not job.get("enabled"):
                nxt = next_run(job["spec"], now)
                job["next_run"] = nxt.isoformat() if nxt else None
                if nxt is None:
                    raise ValueError("That one-off time has passed. Give it a new time.")
            job.update(changes)
            self._write(jobs)
            return job

    def delete(self, job_id: str) -> bool:
        with self._lock:
            jobs = self._read()
            kept = [j for j in jobs if j.get("id") != job_id]
            self._write(kept)
            return len(kept) < len(jobs)

    def claim_due(self, now: dt.datetime) -> list[dict]:
        """Jobs due now. Moves each one's next run on (so it can't run twice) before returning it.
        A run missed long ago (Skein was closed) is skipped and noted instead."""
        due = []
        with self._lock:
            jobs = self._read()
            changed = False
            for job in jobs:
                if not job.get("enabled") or not job.get("next_run"):
                    continue
                at = dt.datetime.fromisoformat(job["next_run"])
                if at > now:
                    continue
                nxt = next_run(job["spec"], now)
                job["next_run"] = nxt.isoformat() if nxt else None
                if job["spec"].get("kind") == "once":
                    job["enabled"] = False
                changed = True
                if (now - at).total_seconds() > CATCH_UP:
                    job["last_status"] = f"Missed the {at.strftime('%a %H:%M')} run (Skein wasn't running)."
                    continue
                due.append(dict(job))
            if changed:
                self._write(jobs)
        return due


class Scheduler:
    """Checks for due tasks every few seconds and runs each in its own thread."""

    def __init__(self, store: ScheduleStore, run_job: Callable[[dict], None], interval: float = 15):
        self.store = store
        self.run_job = run_job
        self.interval = interval
        self.stopped = threading.Event()
        self.running: set[str] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="skein-scheduler", daemon=True).start()

    def stop(self) -> None:
        self.stopped.set()

    def _loop(self) -> None:
        while not self.stopped.is_set():
            self.tick()
            self.stopped.wait(self.interval)

    def tick(self, now: dt.datetime | None = None) -> list[str]:
        started = []
        for job in self.store.claim_due(now or dt.datetime.now()):
            with self._lock:
                if job["id"] in self.running:
                    continue
                self.running.add(job["id"])
            started.append(job["id"])
            threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return started

    def run_now(self, job_id: str) -> bool:
        job = self.store.get(job_id)
        with self._lock:
            if job is None or job_id in self.running:
                return False
            self.running.add(job_id)
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return True

    def finished(self, job_id: str) -> None:
        with self._lock:
            self.running.discard(job_id)

    def _run(self, job: dict) -> None:
        try:
            self.run_job(job)
        except Exception as e:  # noqa: BLE001 - keep the scheduler alive
            self.store.update(job["id"], last_status=f"Failed: {type(e).__name__}: {e}")
        finally:
            with self._lock:
                self.running.discard(job["id"])
