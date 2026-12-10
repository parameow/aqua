from __future__ import annotations

import datetime
import json

import pytest

from skein import billing
from skein.agent import Agent
from skein.errors import friendly_error

from .conftest import FakeClient, RecordingUI, make_message


def text(t):
    return {"type": "text", "text": t}


def big_message(t="ok"):
    # 1M input tokens and 100k output on Opus: $4 + $2 = $6.
    return make_message([text(t)], usage={"input_tokens": 1_000_000, "output_tokens": 100_000})


def test_prices_and_costs():
    assert billing.price_for("claude-opus-5-5[1m]") == billing.PRICES["claude-opus-5-5"]
    assert billing.price_for("gpt-9") is None
    usage = {"input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000, "cache_write": 1_000_000}
    assert billing.cost_of(usage, billing.PRICES["claude-haiku-5-5"]) == pytest.approx(0.735)
    assert billing.cost_of(usage, None) == 0


def test_each_request_is_recorded(config, workdir):
    agent = Agent(config, FakeClient([big_message()]), RecordingUI(), cwd=workdir)
    agent.run("hi")
    [entry] = billing.entries(config)
    assert entry["kind"] == "model" and entry["session"] == agent.session.id
    assert entry["cost"] == pytest.approx(6.0) and entry["input"] == 1_000_000
    assert billing.month_spent(config) == pytest.approx(6.0)


def test_local_models_are_free_and_not_recorded(config, workdir):
    config.provider = "ollama"
    agent = Agent(config, FakeClient([big_message()]), RecordingUI(), cwd=workdir)
    agent._track_usage(big_message())
    assert billing.entries(config) == []


def test_warns_once_at_80_percent_then_stops_before_going_over(config, workdir):
    config.monthly_limit = 14
    ui = RecordingUI()
    agent = Agent(config, FakeClient([big_message("one"), big_message("two"), big_message("three")]), ui,
                  cwd=workdir)
    agent.run("first")  # $6 spent
    agent.run("second")  # $12 spent: 86% of the limit
    assert not any(e[0] == "notice" for e in ui.events)
    # The next request would cost about $6 more and pass $14, so it isn't sent.
    with pytest.raises(billing.LimitReached) as info:
        agent.run("third")
    message, fatal = friendly_error(info.value, config.model)
    assert fatal and "$12.00 of $14.00" in message
    assert len(billing.entries(config)) == 2

    config.monthly_limit = 14.5  # 83%: one warning, then quiet for the rest of the month
    agent2 = Agent(config, FakeClient([make_message([text("a")]), make_message([text("b")])]), ui, cwd=workdir)
    agent2.run("small")
    agent2.run("small again")
    warnings = [e for e in ui.events if e[0] == "notice" and "Heads up" in e[1]]
    assert len(warnings) == 1 and "$12.00 of this month's $14.50" in warnings[0][1]


def test_summary(config, monkeypatch):
    now = datetime.datetime(2026, 12, 10, 15, 0)
    monkeypatch.setattr(billing, "_now", lambda: now)
    path = billing.ledger_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"t": "2026-11-30T10:00:00", "kind": "model", "session": "old", "source": "app", "model": "claude-opus-5-5", "cost": 5},
        {"t": "2026-12-01T09:00:00", "kind": "model", "session": "s1", "source": "app", "model": "claude-opus-5-5", "cost": 2},
        {"t": "2026-12-09T09:00:00", "kind": "model", "session": "job", "source": "schedule", "model": "claude-haiku-5-5", "cost": 0.5, "title": "Morning news"},
        {"t": "2026-12-10T09:00:00", "kind": "model", "session": "s1", "source": "app", "model": "claude-opus-5-5", "cost": 1},
        {"t": "2026-12-10T09:30:00", "kind": "model", "session": "s1-review", "source": "learning", "model": "claude-opus-5-5", "cost": 0.25},
        {"t": "2026-12-10T10:00:00", "kind": "helper", "helper": "claude", "ok": True, "seconds": 30},
        {"t": "2026-12-10T11:00:00", "kind": "helper", "helper": "claude", "ok": False, "seconds": 5},
        "not json",
    ]
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")
    s = billing.summary(config, lambda sid: {"s1": "Budget app"}.get(sid, ""))
    assert s["today"] == 1.25 and s["week"] == 1.75 and s["month"] == 3.75 and s["all"] == 8.75
    assert [c["label"] for c in s["chats"]] == ["Budget app", "Morning news"]  # no learning copies
    assert {g["label"] for g in s["sources"]} == {"This app", "Scheduled tasks", "Learning in the background"}
    assert s["helpers"] == [{"helper": "claude", "jobs": 2, "failed": 1, "seconds": 35}]
    assert len(s["days"]) == 30 and s["days"][-1] == {"day": "2026-12-10", "cost": 1.25}
    assert s["forecast"] == pytest.approx(3.75 / (9 + 15 / 24) * 31, abs=0.01)
