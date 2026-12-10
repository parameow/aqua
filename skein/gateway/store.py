"""What the messaging connections remember, in ~/.skein/gateway.json (readable by you only).

    {
      "telegram": {"token": "123:abc", "enabled": true},
      "discord": {"token": "...", "enabled": true},
      "allowed": [{"platform": "telegram", "user_id": "42", "name": "Sam"}],
      "pending": [{"platform": "telegram", "user_id": "99", "name": "Alex", "code": "482913",
                   "chat_id": "99", "at": 1765000000}],
      "chats": {"telegram:42": "<session id>"},
      "home": {"telegram": "42"}        # where scheduled results go by default
    }
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path

PLATFORMS = ("telegram", "discord")
MAX_PENDING = 10
PENDING_TTL = 24 * 3600


class GatewayStore:
    def __init__(self, home: Path):
        self.path = home / "gateway.json"
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)  # it holds the bot tokens
        except OSError:
            pass
        tmp.replace(self.path)

    def data(self) -> dict:
        with self._lock:
            return self._read()

    def update(self, fn) -> object:
        with self._lock:
            data = self._read()
            result = fn(data)
            self._write(data)
            return result

    # -- tokens -----------------------------------------------------------------

    def token(self, platform: str) -> str:
        entry = self.data().get(platform) or {}
        return str(entry.get("token") or "") if entry.get("enabled", True) else ""

    def set_token(self, platform: str, token: str) -> None:
        def fn(d):
            d[platform] = {"token": token, "enabled": True}
        self.update(fn)

    def remove(self, platform: str) -> None:
        def fn(d):
            d.pop(platform, None)
            d["allowed"] = [a for a in d.get("allowed", []) if a.get("platform") != platform]
            d["pending"] = [p for p in d.get("pending", []) if p.get("platform") != platform]
            d["chats"] = {k: v for k, v in (d.get("chats") or {}).items() if not k.startswith(platform + ":")}
            (d.get("home") or {}).pop(platform, None)
        self.update(fn)

    # -- who may talk to Skein ----------------------------------------------------

    def allowed(self, platform: str, user_id: str) -> bool:
        return any(a.get("platform") == platform and str(a.get("user_id")) == str(user_id)
                   for a in self.data().get("allowed", []))

    def request(self, platform: str, user_id: str, name: str, chat_id: str) -> tuple[str, bool]:
        """A stranger wrote in. Returns (their code, whether this is a new request)."""
        def fn(d):
            now = time.time()
            pending = [p for p in d.get("pending", []) if now - p.get("at", 0) < PENDING_TTL]
            for p in pending:
                if p["platform"] == platform and p["user_id"] == str(user_id):
                    d["pending"] = pending
                    return p["code"], False
            if len(pending) >= MAX_PENDING:
                d["pending"] = pending
                return "", False
            code = f"{secrets.randbelow(10**6):06d}"
            pending.append({"platform": platform, "user_id": str(user_id), "name": name[:60],
                            "chat_id": str(chat_id), "code": code, "at": now})
            d["pending"] = pending
            return code, True
        return self.update(fn)

    def approve(self, code: str) -> dict | None:
        """Let in whoever has this code. Returns their request, or None."""
        def fn(d):
            pending = d.get("pending", [])
            hit = next((p for p in pending if p.get("code") == str(code).strip()), None)
            if hit is None:
                return None
            d["pending"] = [p for p in pending if p is not hit]
            allowed = [a for a in d.get("allowed", [])
                       if not (a.get("platform") == hit["platform"] and a.get("user_id") == hit["user_id"])]
            allowed.append({"platform": hit["platform"], "user_id": hit["user_id"], "name": hit["name"]})
            d["allowed"] = allowed
            d.setdefault("home", {}).setdefault(hit["platform"], hit["chat_id"])
            return hit
        return self.update(fn)

    def deny(self, code: str) -> bool:
        def fn(d):
            before = len(d.get("pending", []))
            d["pending"] = [p for p in d.get("pending", []) if p.get("code") != str(code).strip()]
            return len(d["pending"]) < before
        return self.update(fn)

    def forget(self, platform: str, user_id: str) -> bool:
        def fn(d):
            before = len(d.get("allowed", []))
            d["allowed"] = [a for a in d.get("allowed", [])
                            if not (a.get("platform") == platform and a.get("user_id") == str(user_id))]
            return len(d["allowed"]) < before
        return self.update(fn)

    # -- conversations ------------------------------------------------------------

    def session_for(self, key: str) -> str:
        return str((self.data().get("chats") or {}).get(key) or "")

    def set_session(self, key: str, session_id: str) -> None:
        def fn(d):
            d.setdefault("chats", {})[key] = session_id
        self.update(fn)

    def home(self, platform: str) -> str:
        return str((self.data().get("home") or {}).get(platform) or "")

    def set_home(self, platform: str, chat_id: str) -> None:
        def fn(d):
            d.setdefault("home", {})[platform] = str(chat_id)
        self.update(fn)

    def public(self) -> dict:
        """Everything but the tokens, for the app window."""
        d = self.data()
        return {
            "configured": {p: bool((d.get(p) or {}).get("token")) for p in PLATFORMS},
            "allowed": d.get("allowed", []),
            "pending": [{k: p[k] for k in ("platform", "name", "code", "at") if k in p}
                        for p in d.get("pending", []) if time.time() - p.get("at", 0) < PENDING_TTL],
            "home": d.get("home") or {},
        }
