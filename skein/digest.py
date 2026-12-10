"""The daily summary: what Skein did since the last one, what it cost and what needs you.

It's put together from Skein's own records (chats, scheduled tasks, the spending ledger,
connection requests), not by a model, so it's free and can't make anything up. It runs as
a scheduled task of kind "summary" (see schedule.py and background.py).
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from . import billing


def _money(d: float) -> str:
    return f"${d:,.2f}"


def _names(items: list[str], n: int = 4) -> str:
    shown = [f"“{t}”" for t in items[:n]]
    more = len(items) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def build(config: Any, jobs: list[dict], pending: list[dict] | None = None,
          now: dt.datetime | None = None, since: dt.datetime | None = None) -> str:
    """The summary as Markdown. since defaults to 24 hours before now."""
    now = now or dt.datetime.now()
    since = since or now - dt.timedelta(days=1)
    lines = [f"**Your day with Skein**, {now.strftime('%A')} {now.day} {now.strftime('%B')}", ""]
    needs: list[str] = []

    # Chats you had (not the scheduled runs, which are listed with their tasks).
    chats = []
    for path in sorted(config.sessions_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if dt.datetime.fromtimestamp(path.stat().st_mtime) < since:
            break
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("source") == "schedule" or not data.get("messages"):
            continue
        chats.append((data.get("title") or "Untitled chat", data.get("source") or ""))
    if chats:
        where = {s for _, s in chats if s in ("telegram", "discord")}
        lines.append(f"- **Chats:** {len(chats)} — {_names([t for t, _ in chats])}"
                     + (f" (some from {' and '.join(sorted(w.title() for w in where))})" if where else "") + ".")
    else:
        lines.append("- **Chats:** none.")

    # Scheduled tasks that ran.
    ran, failed = [], []
    for job in jobs:
        if job.get("kind") == "summary" or not job.get("last_run"):
            continue
        try:
            when = dt.datetime.fromisoformat(job["last_run"])
        except ValueError:
            continue
        if when < since:
            continue
        status = str(job.get("last_status") or "")
        (ran if status.startswith("Done") else failed).append((job["name"], status))
    if ran or failed:
        text = f"- **Scheduled tasks:** {len(ran) + len(failed)} ran"
        text += f", {len(failed)} failed." if failed else ", all fine."
        lines.append(text)
        for name, status in failed:
            needs.append(f"“{name}” failed: {status.removeprefix('Failed: ')[:160]}")
    upcoming = sorted((j["next_run"], j["name"]) for j in jobs
                      if j.get("enabled", True) and j.get("next_run") and j.get("kind") != "summary")
    if upcoming:
        nxt, name = upcoming[0]
        try:
            at = dt.datetime.fromisoformat(nxt)
            lines.append(f"- **Next up:** “{name}” at {at.strftime('%H:%M')}"
                         + ("" if at.date() == now.date() else f" on {at.strftime('%A')}") + ".")
        except ValueError:
            pass

    # Helpers and spending.
    entries = billing.entries(config, since)
    helpers: dict[str, list[int]] = {}
    for e in entries:
        if e.get("kind") == "helper":
            h = helpers.setdefault(e.get("helper") or "?", [0, 0])
            h[0] += 1
            h[1] += 0 if e.get("ok") else 1
    if helpers:
        lines.append("- **Helpers:** " + ", ".join(
            f"{k.title() if k != 'chatgpt' else 'ChatGPT'} {n} {'job' if n == 1 else 'jobs'}"
            + (f" ({bad} failed)" if bad else "") for k, (n, bad) in sorted(helpers.items())) + ".")
    spent = sum(e.get("cost") or 0 for e in entries if e.get("kind") == "model")
    month = billing.month_spent(config, now)
    limit = billing.limit_of(config)
    if spent or month or limit:
        text = f"- **Spent:** {_money(spent)} since yesterday, {_money(month)} so far in {now.strftime('%B')}"
        if limit:
            text += f" ({round(month / limit * 100)}% of your {_money(limit)} limit)"
            if month >= limit:
                needs.append(f"You've reached this month's {_money(limit)} limit, so Skein won't ask Claude "
                             "again until next month. Raise it on the Billing page if you need to.")
            elif month >= limit * billing.WARN_AT:
                needs.append(f"You've used {round(month / limit * 100)}% of this month's limit.")
        lines.append(text + ".")
    elif getattr(config, "provider", "") == "ollama":
        lines.append("- **Spent:** nothing (you're on a free local model).")

    for p in pending or []:
        needs.append(f"{p.get('name') or 'Someone'} wants to talk to Skein on {str(p.get('platform', '')).title()}. "
                     "Allow or ignore them in Connections.")

    lines.append("")
    if needs:
        lines.append("**Needs you**")
        lines.extend(f"- {n}" for n in needs)
    else:
        lines.append("Nothing needs you.")
    return "\n".join(lines)
