"""Use Skein from a phone: an opt-in second listener for your home Wi-Fi (or Tailscale).

The app window normally listens on 127.0.0.1 only. When you switch on phone access, Skein also
listens on your network, on its own port, with stricter rules than the window on your computer:

- A phone gets in by pairing once: it types the 6-digit code shown on the computer (Connections →
  Phone). The code changes every 10 minutes, works once, and stops after a few wrong tries.
- Pairing gives that phone its own key. Only a hash of it is kept (in ~/.skein/phones.json), and
  you can remove a phone from the computer at any time. The computer's own key never leaves it.
- Requests must name the computer by an IP address or a `.local` name, so a web page that points
  its own domain at your computer (DNS rebinding) can't talk to Skein.
- Adding or removing phones, and turning phone access on or off, only work from the computer.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import socket
import threading
import time
from pathlib import Path

CODE_LIFETIME = 10 * 60   # seconds a pairing code lasts
CODE_TRIES = 5            # wrong guesses before a code stops working
MAX_PHONES = 10
NAME_LIMIT = 40


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def host_ok(host_header: str) -> bool:
    """True for Host headers a phone on your network sends: an IP address or a .local name."""
    host = (host_header or "").strip().lower()
    if not host:
        return False
    if host.startswith("["):  # [IPv6]:port
        end = host.find("]")
        if end < 0:
            return False
        name = host[1:end]
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    label = name[:-len(".local")] if name.endswith(".local") else ""
    return bool(label) and all(part and part.replace("-", "").isalnum() for part in label.split("."))


def addresses() -> list[str]:
    """This computer's addresses a phone can reach: the Wi-Fi/LAN one first, then Tailscale's."""
    found: list[str] = []
    try:  # the address the computer would use to reach the internet (nothing is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    good, seen = [], set()
    for ip in found:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or ip in seen:
            continue
        seen.add(ip)
        good.append(ip)
    tailscale = ipaddress.ip_network("100.64.0.0/10")
    return sorted(good, key=lambda ip: ipaddress.ip_address(ip) in tailscale)


def is_tailscale(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


class Phones:
    """Paired phones and the current pairing code."""

    def __init__(self, home: Path):
        self.path = home / "phones.json"
        self._lock = threading.Lock()
        self._code = ""
        self._code_until = 0.0
        self._tries = 0
        self._seen_saved: dict[str, float] = {}

    # -- storage --

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [p for p in data.get("phones", []) if isinstance(p, dict) and p.get("id") and p.get("hash")]

    def _save(self, phones: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"phones": phones}, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def list(self) -> list[dict]:
        """The paired phones, without their key hashes (safe to show in the app)."""
        with self._lock:
            return [{k: p.get(k) for k in ("id", "name", "added", "last_seen")} for p in self._load()]

    # -- pairing --

    def code(self, fresh: bool = False) -> dict:
        """The current pairing code, making a new one if it ran out (or if asked)."""
        with self._lock:
            now = time.time()
            if fresh or not self._code or now >= self._code_until or self._tries >= CODE_TRIES:
                self._code = f"{secrets.randbelow(1_000_000):06d}"
                self._code_until = now + CODE_LIFETIME
                self._tries = 0
            return {"code": self._code, "expires_in": int(self._code_until - now)}

    def pair(self, code: str, name: str) -> str:
        """Swap a correct pairing code for this phone's own key."""
        code = "".join(ch for ch in str(code) if ch.isdigit())
        name = " ".join(str(name or "").split())[:NAME_LIMIT] or "Phone"
        with self._lock:
            now = time.time()
            if not self._code or now >= self._code_until or self._tries >= CODE_TRIES:
                raise PermissionError("That code has run out. Look on your computer for the new one.")
            if not secrets.compare_digest(code, self._code):
                self._tries += 1
                left = CODE_TRIES - self._tries
                if left <= 0:
                    self._code = ""
                    raise PermissionError("Too many wrong codes. Look on your computer for the new one.")
                raise PermissionError(f"That's not the code. {left} more {'try' if left == 1 else 'tries'}.")
            self._code = ""  # one use
            phones = self._load()
            if len(phones) >= MAX_PHONES:
                raise PermissionError(f"Skein already has {MAX_PHONES} phones. Remove one on your computer first.")
            token = secrets.token_urlsafe(32)
            phones.append({"id": secrets.token_hex(4), "name": name, "hash": _hash(token),
                           "added": int(now), "last_seen": int(now)})
            self._save(phones)
            return token

    def check(self, token: str) -> str | None:
        """The id of the phone this key belongs to, or None."""
        if not token or len(token) > 200:
            return None
        digest = _hash(token)
        with self._lock:
            phones = self._load()
            match = next((p for p in phones if secrets.compare_digest(p["hash"], digest)), None)
            if match is None:
                return None
            now = time.time()
            if now - self._seen_saved.get(match["id"], 0) > 300:  # note "last used" now and then
                self._seen_saved[match["id"]] = now
                match["last_seen"] = int(now)
                self._save(phones)
            return match["id"]

    def remove(self, phone_id: str) -> bool:
        with self._lock:
            phones = self._load()
            kept = [p for p in phones if p["id"] != phone_id]
            if len(kept) == len(phones):
                return False
            self._save(kept)
            return True
