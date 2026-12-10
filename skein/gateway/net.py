"""HTTPS for the bots: trust the same certificates the computer does.

Python's own list of trusted certificates can be empty (the python.org installer for macOS
leaves it empty) or miss a certificate that a security program, VPN or work network adds to
check traffic. The browser trusts those through the system, so the bots should too.
``truststore`` (already installed with the anthropic package) asks macOS, Windows or Linux to
check each certificate, as the browser does; without it we fall back to Python's own list.
"""

from __future__ import annotations

import ssl
import threading
import urllib.request

_lock = threading.Lock()
_context: ssl.SSLContext | None = None


def ssl_context() -> ssl.SSLContext:
    global _context
    with _lock:
        if _context is None:
            try:
                import truststore
                _context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            except Exception:  # noqa: BLE001 - not installed, or this system isn't supported
                _context = ssl.create_default_context()
        return _context


def urlopen(req, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())


def reach_error(service: str, e: OSError) -> str:
    """What to tell the user when we couldn't reach Telegram or Discord."""
    text = str(e)
    if "CERTIFICATE_VERIFY_FAILED" in text or isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) \
            or isinstance(e, ssl.SSLCertVerificationError):
        return (f"Couldn't check {service}'s security certificate. A VPN, antivirus or work network "
                "may be checking your internet traffic. Retrying…")
    return f"Couldn't reach {service} ({e}). Retrying…"
