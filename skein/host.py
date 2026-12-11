"""Skein Cloud: share your trained Skein model with other people.

`skein host` runs a small web server in front of Ollama on your own computer. Each person
uses a licence key from your Polar shop (a free one, or a paid Pro one); the server checks
the key with Polar, gives each plan a daily allowance of tokens, and passes chats through
to the model. Ollama itself is never reachable from outside, and nothing but chat goes in.

Plans can also include Claude: a monthly allowance in dollars, spent at Anthropic's prices
through your own Anthropic API key (set SKEIN_CLOUD_ANTHROPIC_KEY, or ANTHROPIC_API_KEY,
before `skein host`). The key never leaves this computer.

Put it on the internet with a Cloudflare Tunnel (see the README). Settings live in
~/.skein/host.json, which `skein host` writes the first time with the defaults below.

    POST /v1/chat    Ollama's /api/chat format, streamed back the same way
    GET  /v1/usage   {"plan", "used", "allowance", "resets_at", "context", "claude": {...}}
    GET  /v1/health  {"ok": true}
    POST /anthropic/v1/messages   Anthropic's Messages API, for plans that include Claude

Every request carries the key as `Authorization: Bearer <key>` (or `x-api-key`). Only a hash of each key
is stored, in ~/.skein/host.db, with how many tokens it used each day.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import billing
from .config import Config

POLAR_API = "https://api.polar.sh"
ANTHROPIC_API = "https://api.anthropic.com"
KEY_VARS = ("SKEIN_CLOUD_ANTHROPIC_KEY", "ANTHROPIC_API_KEY")
WEB_SEARCH_PRICE = 0.01  # dollars per search Claude runs
DEFAULTS: dict = {
    "port": 8790,
    "ollama": "http://127.0.0.1:11434",
    "model": "loom",           # the Ollama model to serve: yours, from `skein model`
    "num_ctx": 16384,          # context window every request gets
    "max_output": 4096,        # most tokens one reply may write
    "parallel": 2,             # chats the graphics card answers at once; others wait
    "polar": {"organization_id": "", "api": POLAR_API},
    "anthropic_api": ANTHROPIC_API,
    # A key's benefit decides its plan. Copy each benefit's id from Polar.
    # daily_tokens: the Skein model, per day. claude_dollars: Claude, per month, at Anthropic's prices.
    "plans": [
        {"name": "Free", "benefit_id": "", "daily_tokens": 100_000, "claude_dollars": 0},
        {"name": "Plus", "benefit_id": "", "daily_tokens": 2_000_000, "claude_dollars": 3},
        {"name": "Pro", "benefit_id": "", "daily_tokens": 5_000_000, "claude_dollars": 25},
        {"name": "Max", "benefit_id": "", "daily_tokens": 10_000_000, "claude_dollars": 60},
    ],
}
MAX_CLAUDE_BODY = 32 * 1024 * 1024
MAX_BODY = 4 * 1024 * 1024
MAX_MESSAGES = 400
MAX_TOOLS = 64
ROLES = {"system", "user", "assistant", "tool"}
GOOD_FOR = 3600        # trust a valid key this long before asking Polar again
BAD_FOR = 600          # and an invalid one this long
GRACE = 24 * 3600      # if Polar can't be reached, a key that was valid stays valid this long
WAIT_FOR_TURN = 90     # seconds a chat waits for the graphics card before giving up
FAILS_PER_10_MIN = 30  # wrong keys from one address before it has to wait
CLAUDE_AT_ONCE = 4     # Claude requests one key may have going at the same time


class HostError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# -- settings ------------------------------------------------------------------

def settings_path(config: Config) -> Path:
    return config.home / "host.json"


def load_settings(config: Config) -> dict:
    path = settings_path(config)
    data: dict = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError(f"{path} should hold a JSON object.")
    out = json.loads(json.dumps(DEFAULTS))
    for key, value in data.items():
        if key in out:
            out[key] = value
    out["polar"] = {**DEFAULTS["polar"], **(data.get("polar") or {})}
    return out


def write_default_settings(config: Config) -> Path:
    path = settings_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULTS, indent=2) + "\n", encoding="utf-8")
    return path


def problems(settings: dict) -> list[str]:
    """What's missing before people can use the server."""
    out = []
    if not str(settings["polar"].get("organization_id") or "").strip():
        out.append("polar.organization_id is empty: copy your organisation id from Polar (Settings).")
    plans = settings.get("plans")
    if not isinstance(plans, list) or not plans:
        out.append("plans is empty: add at least one plan.")
    else:
        for p in plans:
            if not isinstance(p, dict) or not str(p.get("benefit_id") or "").strip():
                out.append(f"plan {p.get('name', '?') if isinstance(p, dict) else p!r} has no benefit_id: "
                           "copy the licence key benefit's id from Polar.")
            elif not isinstance(p.get("daily_tokens"), int) or isinstance(p.get("daily_tokens"), bool) \
                    or p["daily_tokens"] < 0:
                out.append(f"plan {p.get('name', '?')} needs daily_tokens as a whole number.")
            elif not isinstance(p.get("claude_dollars", 0), (int, float)) or isinstance(p.get("claude_dollars"), bool) \
                    or p.get("claude_dollars", 0) < 0:
                out.append(f"plan {p.get('name', '?')} needs claude_dollars as a number (0 for none).")
        if any(isinstance(p, dict) and (p.get("claude_dollars") or 0) > 0 for p in plans) and not anthropic_key():
            out.append("Some plans include Claude, but there's no Anthropic API key: set "
                       "SKEIN_CLOUD_ANTHROPIC_KEY before `skein host` (or set those plans' claude_dollars to 0).")
    return out


def anthropic_key() -> str:
    return next((os.environ[v].strip() for v in KEY_VARS if os.environ.get(v, "").strip()), "")


# -- keys and usage ------------------------------------------------------------

def key_id(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def today(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%d")


def this_month(now: float | None = None) -> str:
    return today(now)[:7]


def month_resets_at(now: float | None = None) -> str:
    d = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    nxt = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=timezone.utc)
    return nxt.isoformat().replace("+00:00", "Z")


def resets_at(now: float | None = None) -> str:
    d = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    nxt = (d + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return nxt.isoformat().replace("+00:00", "Z")


class Ledger:
    """Which keys are good, and what each one used today. One SQLite file."""

    def __init__(self, path: Path | str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(
            "CREATE TABLE IF NOT EXISTS keys (id TEXT PRIMARY KEY, plan TEXT, valid INTEGER, checked REAL,"
            " good_until REAL);"
            "CREATE TABLE IF NOT EXISTS usage (id TEXT, day TEXT, tokens INTEGER, requests INTEGER,"
            " PRIMARY KEY (id, day));"
            "CREATE TABLE IF NOT EXISTS claude (id TEXT, month TEXT, dollars REAL, requests INTEGER,"
            " PRIMARY KEY (id, month));"
        )
        self._db.commit()

    def cached(self, kid: str) -> tuple | None:
        with self._lock:
            return self._db.execute("SELECT plan, valid, checked, good_until FROM keys WHERE id=?", (kid,)).fetchone()

    def remember(self, kid: str, plan: str, valid: bool, now: float) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO keys (id, plan, valid, checked, good_until) VALUES (?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET plan=excluded.plan, valid=excluded.valid, checked=excluded.checked, "
                "good_until=excluded.good_until",
                (kid, plan, int(valid), now, now + GRACE if valid else 0),
            )
            self._db.commit()

    def used(self, kid: str, day: str) -> int:
        with self._lock:
            row = self._db.execute("SELECT tokens FROM usage WHERE id=? AND day=?", (kid, day)).fetchone()
        return int(row[0]) if row else 0

    def add(self, kid: str, day: str, tokens: int) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO usage (id, day, tokens, requests) VALUES (?,?,?,1) "
                "ON CONFLICT(id, day) DO UPDATE SET tokens=tokens+excluded.tokens, requests=requests+1",
                (kid, day, max(0, int(tokens))),
            )
            self._db.commit()

    def claude_spent(self, kid: str, month: str) -> float:
        with self._lock:
            row = self._db.execute("SELECT dollars FROM claude WHERE id=? AND month=?", (kid, month)).fetchone()
        return float(row[0]) if row else 0.0

    def add_claude(self, kid: str, month: str, dollars: float) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO claude (id, month, dollars, requests) VALUES (?,?,?,1) "
                "ON CONFLICT(id, month) DO UPDATE SET dollars=dollars+excluded.dollars, requests=requests+1",
                (kid, month, max(0.0, float(dollars))),
            )
            self._db.commit()

    def claude_totals(self, month: str) -> dict:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*), COALESCE(SUM(dollars),0) FROM claude WHERE month=?",
                                   (month,)).fetchone()
        return {"people": row[0], "dollars": round(row[1], 2)}

    def totals(self, day: str) -> dict:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*), COALESCE(SUM(tokens),0), COALESCE(SUM(requests),0) "
                                   "FROM usage WHERE day=?", (day,)).fetchone()
        return {"people": row[0], "tokens": row[1], "requests": row[2]}


def polar_check(settings: dict, key: str, timeout: float = 10) -> dict | None:
    """Ask Polar about a key. The key's details when it's valid, None when it isn't.

    Raises OSError when Polar can't be reached or answers strangely."""
    polar = settings["polar"]
    body = json.dumps({"key": key, "organization_id": polar["organization_id"]}).encode("utf-8")
    req = urllib.request.Request(
        str(polar.get("api") or POLAR_API).rstrip("/") + "/v1/customer-portal/license-keys/validate",
        data=body, method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "skein-host"},
    )
    from .gateway.net import urlopen

    try:
        with urlopen(req, timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (404, 422):  # not found, revoked, disabled, expired, or not a key at all
            return None
        raise OSError(f"Polar answered {e.code}") from e
    except ValueError as e:
        raise OSError("Polar's answer wasn't JSON") from e
    return data if isinstance(data, dict) else None


# -- the server ----------------------------------------------------------------

class Host:
    def __init__(self, settings: dict, ledger: Ledger, check: Callable[[dict, str], dict | None] = polar_check,
                 opener: Any = None, clock: Callable[[], float] = time.time):
        self.settings = settings
        self.ledger = ledger
        self.check = check
        self.clock = clock
        self.turns = threading.BoundedSemaphore(max(1, int(settings.get("parallel") or 1)))
        self._busy: set[str] = set()
        self._claude: dict[str, int] = {}
        self._busy_lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        self._fails_lock = threading.Lock()
        # Talk to Ollama directly, never through an HTTP proxy.
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # who is asking -------------------------------------------------------------

    def _plan_named(self, benefit_id: str) -> dict | None:
        for p in self.settings.get("plans") or []:
            if isinstance(p, dict) and str(p.get("benefit_id") or "") == benefit_id and benefit_id:
                return p
        return None

    def _plan_by_name(self, name: str) -> dict | None:
        for p in self.settings.get("plans") or []:
            if isinstance(p, dict) and p.get("name") == name:
                return p
        return None

    def _too_many_fails(self, addr: str) -> bool:
        now = self.clock()
        with self._fails_lock:
            recent = [t for t in self._fails.get(addr, []) if now - t < 600]
            self._fails[addr] = recent
            return len(recent) >= FAILS_PER_10_MIN

    def _failed(self, addr: str) -> None:
        with self._fails_lock:
            self._fails.setdefault(addr, []).append(self.clock())

    def plan_for(self, key: str, addr: str = "") -> tuple[str, dict]:
        """(key id, plan) for a key, or HostError."""
        key = (key or "").strip()
        if not key or len(key) > 200:
            raise HostError(401, "Add your Skein key in Skein (Skein account), then try again.")
        if self._too_many_fails(addr):
            raise HostError(429, "Too many wrong keys from here. Wait ten minutes, then try again.")
        kid = key_id(key)
        now = self.clock()
        row = self.ledger.cached(kid)
        if row is not None:
            plan_name, valid, checked, good_until = row
            fresh = now - checked < (GOOD_FOR if valid else BAD_FOR)
            plan = self._plan_by_name(plan_name) if valid else None
            if fresh and valid and plan is not None:
                return kid, plan
            if fresh and not valid:
                self._failed(addr)
                raise HostError(403, "That Skein key isn't valid (or has been cancelled). Check it in Skein account.")
        try:
            info = self.check(self.settings, key)
        except OSError:
            if row is not None and row[1] and now < (row[3] or 0):
                plan = self._plan_by_name(row[0])
                if plan is not None:
                    return kid, plan  # Polar is down: keep serving a key that was good recently
            raise HostError(503, "Skein Cloud can't check keys right now. Try again in a few minutes.")
        ok = (info is not None and info.get("status") == "granted"
              and str(info.get("organization_id") or "") == str(self.settings["polar"]["organization_id"]))
        plan = self._plan_named(str(info.get("benefit_id") or "")) if ok and info else None
        if plan is None:
            self.ledger.remember(kid, "", False, now)
            self._failed(addr)
            raise HostError(403, "That Skein key isn't valid (or has been cancelled). Check it in Skein account.")
        self.ledger.remember(kid, str(plan.get("name") or ""), True, now)
        return kid, plan

    def usage(self, key: str, addr: str = "") -> dict:
        kid, plan = self.plan_for(key, addr)
        now = self.clock()
        return {"plan": plan.get("name", ""), "used": self.ledger.used(kid, today(now)),
                "allowance": int(plan.get("daily_tokens") or 0), "resets_at": resets_at(now),
                "context": int(self.settings.get("num_ctx") or 0),
                "claude": {"spent": round(self.ledger.claude_spent(kid, this_month(now)), 4),
                           "allowance": float(plan.get("claude_dollars") or 0),
                           "resets_at": month_resets_at(now)}}

    # the chat -------------------------------------------------------------------

    def chat_body(self, raw: Any) -> dict:
        """The request to send Ollama: only what a chat needs, with our model and limits."""
        if not isinstance(raw, dict):
            raise HostError(400, "Send a JSON object.")
        messages = raw.get("messages")
        if not isinstance(messages, list) or not messages or len(messages) > MAX_MESSAGES:
            raise HostError(400, "messages should be a list of up to 400 messages.")
        clean = []
        for m in messages:
            if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content", ""), str):
                raise HostError(400, "Each message needs a role and text content.")
            out = {"role": m["role"], "content": m.get("content", "")}
            calls = m.get("tool_calls")
            if calls is not None:
                if not isinstance(calls, list) or len(calls) > 32 or not all(isinstance(c, dict) for c in calls):
                    raise HostError(400, "tool_calls should be a list.")
                out["tool_calls"] = calls
            if isinstance(m.get("tool_name"), str):
                out["tool_name"] = m["tool_name"][:100]
            clean.append(out)
        tools = raw.get("tools") or []
        if not isinstance(tools, list) or len(tools) > MAX_TOOLS or not all(isinstance(t, dict) for t in tools):
            raise HostError(400, "tools should be a list of up to 64 tools.")
        body = {
            "model": self.settings["model"], "messages": clean, "tools": tools, "stream": True,
            "options": {"num_ctx": int(self.settings["num_ctx"]), "num_predict": int(self.settings["max_output"])},
        }
        if isinstance(raw.get("think"), bool):
            body["think"] = raw["think"]
        return body

    def start_chat(self, key: str, raw: Any, addr: str = "") -> tuple[str, Any]:
        """Check everything, wait for a turn, and open the stream from Ollama.

        Returns (key id, response). Call finish_chat when done, whatever happens."""
        kid, plan = self.plan_for(key, addr)
        allowance = int(plan.get("daily_tokens") or 0)
        if self.ledger.used(kid, today(self.clock())) >= allowance:
            raise HostError(429, f"You've used today's {plan.get('name', '')} allowance of {allowance:,} tokens "
                                 f"on the Skein model. It resets at midnight (UTC)"
                                 + (", or get Skein Pro for more." if plan is not self._biggest() else "."))
        body = self.chat_body(raw)
        with self._busy_lock:
            if kid in self._busy:
                raise HostError(429, "This key is already in a chat. Wait for it to finish, then try again.")
            self._busy.add(kid)
        try:
            if not self.turns.acquire(timeout=WAIT_FOR_TURN):
                raise HostError(503, "Skein Cloud is busy right now. Try again in a minute.")
            try:
                req = urllib.request.Request(
                    str(self.settings["ollama"]).rstrip("/") + "/api/chat",
                    data=json.dumps(body).encode("utf-8"), method="POST",
                    headers={"Content-Type": "application/json"},
                )
                try:
                    return kid, self.opener.open(req, timeout=600)
                except (urllib.error.URLError, OSError) as e:
                    raise HostError(502, "The Skein model isn't running right now. Try again later.") from e
            except BaseException:
                self.turns.release()
                raise
        except BaseException:
            with self._busy_lock:
                self._busy.discard(kid)
            raise

    def finish_chat(self, kid: str, tokens: int) -> None:
        try:
            if tokens:
                self.ledger.add(kid, today(self.clock()), tokens)
        finally:
            self.turns.release()
            with self._busy_lock:
                self._busy.discard(kid)

    # Claude -------------------------------------------------------------------

    def start_claude(self, key: str, path: str, body: bytes, headers: dict, addr: str = "") -> tuple[str, Any, bool]:
        """Check the plan's Claude allowance and send the request on to Anthropic.

        Returns (key id, response, metered). Anthropic's own errors come back as HTTPError."""
        kid, plan = self.plan_for(key, addr)
        allowance = float(plan.get("claude_dollars") or 0)
        if allowance <= 0:
            raise HostError(403, f"The {plan.get('name', '')} plan doesn't include Claude. Use your own Claude "
                                 "account in Settings, or get a plan that includes it.")
        spent = self.ledger.claude_spent(kid, this_month(self.clock()))
        if spent >= allowance:
            raise HostError(403, f"You've used this month's ${allowance:,.2f} of Claude on the {plan.get('name', '')} "
                                 "plan. It resets on the 1st, or switch to the Skein model until then.")
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HostError(400, "Send JSON.") from None
        metered = path == "/v1/messages"
        if metered and (not isinstance(data, dict) or not isinstance(data.get("model"), str)
                        or billing.price_for(data["model"]) is None):
            raise HostError(400, "Skein Cloud only passes on Claude models it knows the price of.")
        if isinstance(data, dict) and not allowed_extras(data):
            raise HostError(400, "Skein Cloud passes on your own tools, web search and web fetch, "
                                 "but not Anthropic's other built-in tools.")
        api_key = anthropic_key()
        if not api_key:
            raise HostError(503, "Claude isn't set up on Skein Cloud right now. Try again later.")
        with self._busy_lock:
            if self._claude.get(kid, 0) >= CLAUDE_AT_ONCE:
                raise HostError(429, "Too many Claude requests at once on this key. Wait a moment, then try again.")
            self._claude[kid] = self._claude.get(kid, 0) + 1
        try:
            return self._send_claude(kid, path, body, headers, api_key, metered)
        except BaseException:
            self._claude_done(kid)
            raise

    def _claude_done(self, kid: str) -> None:
        with self._busy_lock:
            left = self._claude.get(kid, 0) - 1
            if left > 0:
                self._claude[kid] = left
            else:
                self._claude.pop(kid, None)

    def _send_claude(self, kid: str, path: str, body: bytes, headers: dict, api_key: str,
                     metered: bool) -> tuple[str, Any, bool]:
        out = {"x-api-key": api_key, "content-type": "application/json",
               "anthropic-version": headers.get("anthropic-version") or "2023-06-01",
               "user-agent": "skein-cloud"}
        if headers.get("anthropic-beta"):
            out["anthropic-beta"] = headers["anthropic-beta"]
        req = urllib.request.Request(str(self.settings.get("anthropic_api") or ANTHROPIC_API).rstrip("/") + path,
                                     data=body, method="POST", headers=out)
        from .gateway.net import urlopen

        try:
            return kid, urlopen(req, 600), metered
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as e:
            raise HostError(502, "Skein Cloud couldn't reach Claude. Try again in a minute.") from e

    def finish_claude(self, kid: str, cost: float) -> None:
        try:
            if cost > 0:
                self.ledger.add_claude(kid, this_month(self.clock()), cost)
        finally:
            self._claude_done(kid)

    def _biggest(self) -> dict | None:
        plans = [p for p in self.settings.get("plans") or [] if isinstance(p, dict)]
        return max(plans, key=lambda p: int(p.get("daily_tokens") or 0)) if plans else None


def allowed_extras(data: dict) -> bool:
    """Only what's metered: your own tools plus web search and fetch. Anthropic's other
    built-in tools (code running on their computers, MCP servers) are billed in other ways."""
    if data.get("mcp_servers") or data.get("container"):
        return False
    tools = data.get("tools") or []
    if not isinstance(tools, list):
        return False
    for t in tools:
        if not isinstance(t, dict):
            return False
        kind = str(t.get("type") or "custom")
        if kind != "custom" and not kind.startswith(("web_search_", "web_fetch_")):
            return False
    return True


def tokens_in(chunk: dict) -> int:
    return int(chunk.get("prompt_eval_count") or 0) + int(chunk.get("eval_count") or 0)


class ClaudeMeter:
    """Adds up what one Claude reply cost, from its usage (streamed or not)."""

    def __init__(self):
        self.model = ""
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        self.searches = 0

    def take(self, usage: Any, model: Any = None) -> None:
        if isinstance(model, str) and model:
            self.model = model
        if not isinstance(usage, dict):
            return
        for ours, theirs in (("input", "input_tokens"), ("output", "output_tokens"),
                             ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
            value = usage.get(theirs)
            if isinstance(value, int) and value >= self.usage[ours]:  # streamed counts are running totals
                self.usage[ours] = value
        server = usage.get("server_tool_use")
        if isinstance(server, dict) and isinstance(server.get("web_search_requests"), int):
            self.searches = max(self.searches, server["web_search_requests"])

    def event(self, data: dict) -> None:
        kind = data.get("type")
        if kind == "message_start" and isinstance(data.get("message"), dict):
            self.take(data["message"].get("usage"), data["message"].get("model"))
        elif kind == "message_delta":
            self.take(data.get("usage"))

    def cost(self, requested_model: str = "") -> float:
        price = billing.price_for(self.model or requested_model)
        return billing.cost_of(self.usage, price) + self.searches * WEB_SEARCH_PRICE


def make_handler(host: Host):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SkeinCloud"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # keys stay out of logs
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

        def _addr(self) -> str:
            # Through a Cloudflare Tunnel every request comes from this computer; Cloudflare
            # says who really sent it.
            peer = self.client_address[0]
            if peer in ("127.0.0.1", "::1"):
                return self.headers.get("CF-Connecting-IP", peer)[:64]
            return peer

        def _key(self) -> str:
            auth = self.headers.get("Authorization", "")
            if auth[:7].lower() == "bearer ":
                return auth[7:].strip()
            return self.headers.get("x-api-key", "").strip()

        def _claude_error(self, status: int, message: str) -> None:
            # Anthropic's error shape, so the app's Claude library reads the message.
            self._json(status, {"type": "error", "error": {"type": "skein_cloud", "message": message}})

        def _json(self, status: int, data: dict) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/v1/health":
                return self._json(200, {"ok": True})
            if self.path == "/v1/usage":
                try:
                    return self._json(200, host.usage(self._key(), self._addr()))
                except HostError as e:
                    return self._json(e.status, {"error": str(e)})
            self._json(404, {"error": "Not found."})

        def do_POST(self) -> None:
            if self.path in ("/anthropic/v1/messages", "/anthropic/v1/messages/count_tokens"):
                return self._claude(self.path[len("/anthropic"):])
            if self.path != "/v1/chat":
                return self._json(404, {"error": "Not found."})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY:
                return self._json(413 if length > MAX_BODY else 400, {"error": "The chat is too long to send."})
            try:
                raw = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "Send JSON."})
            try:
                kid, resp = host.start_chat(self._key(), raw, self._addr())
            except HostError as e:
                return self._json(e.status, {"error": str(e)})
            tokens = 0
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                with resp:
                    for line in resp:
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(chunk, dict) and chunk.get("done"):
                            tokens = tokens_in(chunk)
                        self.wfile.write(line if line.endswith(b"\n") else line + b"\n")
                        self.wfile.flush()
            except OSError:
                pass  # they went away; the tokens used so far still count
            finally:
                host.finish_chat(kid, tokens)
            self.close_connection = True

        def _claude(self, path: str) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_CLAUDE_BODY:
                return self._claude_error(413 if length > MAX_CLAUDE_BODY else 400, "The request is too big to send.")
            body = self.rfile.read(length)
            headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                kid, resp, metered = host.start_claude(self._key(), path, body, headers, self._addr())
            except HostError as e:
                return self._claude_error(e.status, str(e))
            except urllib.error.HTTPError as e:  # Anthropic said no: pass its answer on
                detail = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(detail)))
                self.end_headers()
                self.wfile.write(detail)
                return
            meter = ClaudeMeter()
            try:
                requested = json.loads(body).get("model", "")
            except (ValueError, AttributeError):
                requested = ""
            try:
                kind = resp.headers.get("Content-Type", "application/json")
                self.send_response(resp.status)
                self.send_header("Content-Type", kind)
                if resp.headers.get("request-id"):
                    self.send_header("request-id", resp.headers["request-id"])
                self.send_header("Cache-Control", "no-store")
                if "text/event-stream" in kind:
                    self.send_header("Connection", "close")
                    self.end_headers()
                    with resp:
                        for line in resp:
                            if line.startswith(b"data:"):
                                try:
                                    data = json.loads(line[5:])
                                    if isinstance(data, dict):
                                        meter.event(data)
                                except ValueError:
                                    pass
                            self.wfile.write(line)
                            if not line.strip():
                                self.wfile.flush()
                    self.close_connection = True
                else:
                    with resp:
                        detail = resp.read()
                    try:
                        data = json.loads(detail)
                        if isinstance(data, dict):
                            meter.take(data.get("usage"), data.get("model"))
                    except ValueError:
                        pass
                    self.send_header("Content-Length", str(len(detail)))
                    self.end_headers()
                    self.wfile.write(detail)
            except OSError:
                pass  # they went away; what Claude wrote so far still counts
            finally:
                host.finish_claude(kid, meter.cost(requested) if metered else 0.0)

    return Handler


def serve(config: Config, port: int | None = None, say: Callable[[str], None] = print) -> int:
    if not settings_path(config).exists():
        path = write_default_settings(config)
        say(f"Wrote {path}.\nFill in your Polar organisation id and each plan's benefit id, then run "
            "`skein host` again. The README's \"Skein Cloud\" section shows where to find them.")
        return 1
    try:
        settings = load_settings(config)
    except ValueError as e:
        say(f"Couldn't read {settings_path(config)}: {e}")
        return 1
    missing = problems(settings)
    if missing:
        say("Not ready yet:\n" + "\n".join(f"  - {m}" for m in missing))
        return 1
    ledger = Ledger(config.home / "host.db")
    host = Host(settings, ledger)
    port = port or int(settings["port"])
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(host))
    server.daemon_threads = True
    plans = ", ".join(f"{p['name']} {int(p['daily_tokens']):,} tokens a day"
                      + (f" + ${p['claude_dollars']} of Claude a month" if p.get("claude_dollars") else "")
                      for p in settings["plans"])
    say(f"Skein Cloud is serving '{settings['model']}' on http://127.0.0.1:{port} ({plans}).\n"
        "Point your Cloudflare Tunnel at that address. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


USAGE = """skein host            share your Skein model: run Skein Cloud on this computer
skein host --port N   use another port
skein host today      how many people used it today, and how much"""


def main(argv: list[str]) -> int:
    config = Config.load()
    config.ensure_dirs()
    if argv[:1] in (["-h"], ["--help"], ["help"]):
        print(USAGE)
        return 0
    if argv == ["today"]:
        ledger = Ledger(config.home / "host.db")
        t, c = ledger.totals(today()), ledger.claude_totals(this_month())
        print(f"Today: {t['people']} people, {t['requests']} chats, {t['tokens']:,} tokens on the Skein model.\n"
              f"This month: {c['people']} people used ${c['dollars']:,.2f} of Claude.")
        return 0
    port = None
    if len(argv) == 2 and argv[0] == "--port" and argv[1].isdigit():
        port = int(argv[1])
    elif argv:
        print(USAGE)
        return 2
    return serve(config, port)
