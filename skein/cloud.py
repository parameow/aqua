"""Your Skein account: the key for Skein Cloud, and what your plan has left.

A key (free, or from a paid plan) lets Skein use the hosted Skein model, and Claude if
your plan includes it, without setting anything else up. It is kept in
~/.skein/account.json, readable by you only, and never shown in full again.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import Config

# Where Skein Cloud and its shop live. Empty until they're open; config.json can set
# "skein_cloud" to try a server of your own.
CLOUD_URL = ""
GET_KEY_URL = ""     # the free plan's checkout page
PLANS_URL = ""       # the page listing every plan

CONTEXT = 16384      # the Skein model's context window on Skein Cloud

_lock = threading.Lock()


class CloudError(Exception):
    """A problem with Skein Cloud, in words meant for the user."""


def base_url(config: Config) -> str:
    return (str(getattr(config, "skein_cloud", "") or "") or CLOUD_URL).rstrip("/")


def links() -> dict:
    return {"get_key": GET_KEY_URL, "plans": PLANS_URL}


def _path(config: Config) -> Path:
    return config.home / "account.json"


def key(config: Config) -> str:
    try:
        data = json.loads(_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("key") or "") if isinstance(data, dict) else ""


def hint(k: str) -> str:
    return f"…{k[-4:]}" if len(k) >= 8 else ("…" if k else "")


def save_key(config: Config, k: str) -> None:
    path = _path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": k}), encoding="utf-8")
        try:
            tmp.chmod(0o600)  # it's what you paid for
        except OSError:
            pass
        tmp.replace(path)


def forget_key(config: Config) -> None:
    with _lock:
        try:
            _path(config).unlink()
        except FileNotFoundError:
            pass


def check_key_text(k: Any) -> str:
    k = str(k or "").strip()
    if not k or len(k) > 200 or any(c.isspace() for c in k):
        raise ValueError("That doesn't look like a Skein key. Copy it from the email you got, or from Polar.")
    return k


def _get(config: Config, path: str, k: str, timeout: float = 10) -> dict:
    base = base_url(config)
    if not base:
        raise CloudError("Skein Cloud isn't open yet.")
    req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {k}", "Accept": "application/json",
                                                       "User-Agent": "skein"})
    from .gateway.net import urlopen

    try:
        with urlopen(req, timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
        except (ValueError, AttributeError):
            message = ""
        raise CloudError(message or f"Skein Cloud answered {e.code}.") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CloudError("Couldn't reach Skein Cloud. Check your internet connection.") from e
    if not isinstance(data, dict):
        raise CloudError("Skein Cloud answered strangely. Try again later.")
    return data


def usage(config: Config, k: str | None = None) -> dict:
    """Your plan and what's left: {"plan", "used", "allowance", "resets_at", "context", "claude"}."""
    k = key(config) if k is None else k
    if not k:
        raise CloudError("Add your Skein key first.")
    return _get(config, "/v1/usage", k)


def state(config: Config) -> dict:
    """What the account page shows. Never includes the key itself."""
    k = key(config)
    out: dict = {"open": bool(base_url(config)), "has_key": bool(k), "key_hint": hint(k), "links": links(),
                 "using": using(config), "usage": None, "error": ""}
    if k and out["open"]:
        try:
            out["usage"] = usage(config, k)
        except CloudError as e:
            out["error"] = str(e)
    return out


def using(config: Config) -> str:
    """"model" (the hosted Skein model), "claude" (Claude from the plan) or ""."""
    if config.provider == "skein":
        return "model"
    if config.provider == "anthropic" and getattr(config, "claude_from_plan", False):
        return "claude"
    return ""


def claude_client(config: Config):
    """The Claude client: your own account, or your Skein plan's Claude."""
    import anthropic

    if getattr(config, "claude_from_plan", False):
        k, base = key(config), base_url(config)
        if k and base:
            return anthropic.Anthropic(base_url=base + "/anthropic", api_key=k)
    return anthropic.Anthropic()
