"""What Skein has cost you, and the monthly limit.

Every Claude request adds a line to ~/.skein/spending.jsonl with its tokens and its
cost worked out from the price list below; helper jobs (Claude Code, Codex, ...) add a
line too, without a cost, because they bill your own subscriptions. Local models are
free and aren't recorded.

The monthly limit (``monthly_limit`` in config.json, in US dollars; 0 means none) is
checked before every Claude request: at 80% Skein warns once, and it stops before a
request that would take the month over the limit.
"""

from __future__ import annotations

import datetime
import json
import threading
from pathlib import Path
from typing import Any, Callable

# US dollars per million tokens: [input, output, cache read, cache write].
PRICES: dict[str, list[float]] = {
    "claude-opus-5-5": [4, 20, 0.2, 5],
    "claude-sonnet-5-5": [2, 10, 0.1, 2.5],
    "claude-haiku-5-5": [0.1, 0.5, 0.01, 0.125],
}
WARN_AT = 0.8
SOURCES = {"": "This app", "app": "This app", "terminal": "Terminal", "telegram": "Telegram",
           "discord": "Discord", "schedule": "Scheduled tasks", "learning": "Learning in the background"}

_lock = threading.Lock()


class LimitReached(Exception):
    """The month's spending limit would be passed."""


def price_for(model: str) -> list[float] | None:
    """The price of a model, matching dated or suffixed names ("claude-opus-5-5[1m]")."""
    model = str(model or "")
    if model in PRICES:
        return PRICES[model]
    return next((p for name, p in PRICES.items() if model.startswith(name)), None)


def cost_of(usage: dict, price: list[float] | None) -> float:
    if not price:
        return 0.0
    keys = ("input", "output", "cache_read", "cache_write")
    return sum((usage.get(k) or 0) * p for k, p in zip(keys, price)) / 1_000_000


def ledger_path(config: Any) -> Path:
    return config.home / "spending.jsonl"


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def record_request(config: Any, *, session_id: str, source: str, model: str, usage: dict,
                   title: str = "") -> float:
    """Note one Claude request. Returns its cost."""
    cost = cost_of(usage, price_for(model))
    entry = {"t": _now().isoformat(timespec="seconds"), "kind": "model", "session": session_id,
             "source": source or "app", "model": model, "cost": round(cost, 6),
             **{k: int(usage.get(k) or 0) for k in ("input", "output", "cache_read", "cache_write")}}
    if title:
        entry["title"] = title[:80]
    _append(config, entry)
    return cost


def record_helper(config: Any, *, helper: str, ok: bool, seconds: float, session_id: str = "") -> None:
    _append(config, {"t": _now().isoformat(timespec="seconds"), "kind": "helper", "helper": helper,
                     "ok": bool(ok), "seconds": round(seconds, 1), "session": session_id})


def _append(config: Any, entry: dict) -> None:
    path = ledger_path(config)
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # a full disk must never stop the chat


def entries(config: Any, since: datetime.datetime | None = None) -> list[dict]:
    path = ledger_path(config)
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    t = datetime.datetime.fromisoformat(e["t"])
                except (ValueError, KeyError, TypeError):
                    continue
                if since is None or t >= since:
                    e["_t"] = t
                    out.append(e)
    except OSError:
        pass
    return out


def month_start(now: datetime.datetime | None = None) -> datetime.datetime:
    now = now or _now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spent(config: Any, now: datetime.datetime | None = None) -> float:
    return sum(e.get("cost") or 0 for e in entries(config, month_start(now)) if e.get("kind") == "model")


def limit_of(config: Any) -> float:
    try:
        return max(0.0, float(getattr(config, "monthly_limit", 0) or 0))
    except (TypeError, ValueError):
        return 0.0


def check(config: Any, next_cost: float = 0.0) -> str | None:
    """Before a Claude request. Raises LimitReached if it would pass the month's limit;
    returns a one-time warning (at 80%), else None. next_cost is a guess at the request's
    cost (the chat's previous request)."""
    limit = limit_of(config)
    if not limit:
        return None
    spent = month_spent(config)
    if spent >= limit or spent + next_cost > limit:
        raise LimitReached(
            f"You've reached this month's spending limit (${spent:.2f} of ${limit:.2f}), so Skein "
            "stopped before asking Claude again. Raise the limit on the Billing page, or switch to a "
            "free local model."
        )
    if spent >= limit * WARN_AT:
        month = month_start().strftime("%Y-%m")
        flag = config.home / "spending-warned"
        try:
            if flag.read_text(encoding="utf-8").strip() == month:
                return None
        except OSError:
            pass
        try:
            flag.write_text(month, encoding="utf-8")
        except OSError:
            pass
        return f"Heads up: you've used ${spent:.2f} of this month's ${limit:.2f} limit."
    return None


def _week_start(now: datetime.datetime) -> datetime.datetime:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return day - datetime.timedelta(days=day.weekday())


def summary(config: Any, title_of: Callable[[str], str] | None = None, days: int = 30) -> dict:
    """Everything the Billing page shows. title_of looks up a chat's title by its id."""
    now = _now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week, month = _week_start(now), month_start(now)
    first_day = today - datetime.timedelta(days=days - 1)
    since = min(first_day, month)
    all_entries = entries(config)
    models = [e for e in all_entries if e.get("kind") == "model"]
    recent = [e for e in models if e["_t"] >= since]

    def total(start: datetime.datetime) -> float:
        return round(sum(e.get("cost") or 0 for e in models if e["_t"] >= start), 4)

    by_day = {(first_day + datetime.timedelta(days=i)).strftime("%Y-%m-%d"): 0.0 for i in range(days)}
    for e in recent:
        key = e["_t"].strftime("%Y-%m-%d")
        if key in by_day:
            by_day[key] += e.get("cost") or 0

    this_month = [e for e in models if e["_t"] >= month]

    def group(key_of, label_of) -> list[dict]:
        groups: dict[str, dict] = {}
        for e in this_month:
            k = key_of(e)
            g = groups.setdefault(k, {"key": k, "label": label_of(e), "cost": 0.0, "requests": 0})
            g["cost"] += e.get("cost") or 0
            g["requests"] += 1
        return sorted(({**g, "cost": round(g["cost"], 4)} for g in groups.values()),
                      key=lambda g: g["cost"], reverse=True)

    chats = group(lambda e: e.get("session") or "", lambda e: e.get("title") or "")
    chats = [c for c in chats if c["key"] and not c["key"].endswith("-review")][:8]
    for c in chats:
        if not c["label"] and title_of is not None:
            c["label"] = title_of(c["key"])
        c["label"] = c["label"] or "Untitled chat"
    helpers: dict[str, dict] = {}
    for e in all_entries:
        if e.get("kind") == "helper" and e["_t"] >= month:
            h = helpers.setdefault(e.get("helper") or "?", {"helper": e.get("helper") or "?", "jobs": 0,
                                                             "failed": 0, "seconds": 0.0})
            h["jobs"] += 1
            h["failed"] += 0 if e.get("ok") else 1
            h["seconds"] += e.get("seconds") or 0
    limit = limit_of(config)
    spent = total(month)
    # A simple forecast: this month's pace carried to the month's end.
    days_in = (now - month).total_seconds() / 86400
    next_month = (month + datetime.timedelta(days=32)).replace(day=1)
    days_total = (next_month - month).days
    forecast = round(spent / days_in * days_total, 2) if days_in >= 1 and spent else spent
    return {
        "today": total(today), "week": total(week), "month": spent, "all": total(datetime.datetime.min),
        "forecast": forecast, "limit": limit, "warn_at": WARN_AT,
        "month_name": now.strftime("%B"),
        "days": [{"day": d, "cost": round(c, 4)} for d, c in by_day.items()],
        "chats": chats,
        "sources": [{**g, "label": SOURCES.get(g["key"], g["key"].title())}
                    for g in group(lambda e: e.get("source") or "app", lambda e: e.get("source") or "app")],
        "models": group(lambda e: e.get("model") or "?", lambda e: e.get("model") or "?"),
        "helpers": sorted(({**h, "seconds": round(h["seconds"])} for h in helpers.values()),
                          key=lambda h: h["jobs"], reverse=True),
        "provider": getattr(config, "provider", "anthropic"),
        "prices": PRICES,
    }
