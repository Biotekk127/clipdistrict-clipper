"""Owner sign-in: one password (APP_PASSWORD) locks the whole app behind a sign-in screen.

The password is never stored in the code or the repository: it comes from the environment (.env on the owner's
computer or server). A signed cookie keeps the owner signed in for 30 days. Changing the password signs every
browser out. Repeated wrong passwords from one address are slowed down.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

from app import store

COOKIE = "cd_session"
SESSION_DAYS = 30
MAX_FAILS = 5            # wrong passwords allowed per address...
FAIL_WINDOW_S = 15 * 60  # ...in this many seconds

_lock = threading.Lock()
_fails: dict[str, list[float]] = {}
_secret: bytes | None = None


def _key(password: str) -> bytes:
    """Signing key: a random secret kept in the data folder, mixed with the password (so a new password
    invalidates old sessions)."""
    global _secret
    with _lock:
        if _secret is None:
            f = store.DATA_DIR / "session.key"
            try:
                _secret = bytes.fromhex(f.read_text().strip())
            except (OSError, ValueError):
                store.DATA_DIR.mkdir(parents=True, exist_ok=True)
                _secret = secrets.token_bytes(32)
                f.write_text(_secret.hex())
                os.chmod(f, 0o600)
    return hmac.new(_secret, hashlib.sha256(password.encode()).digest(), hashlib.sha256).digest()


def password_matches(given: str, password: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(given.encode()).digest(), hashlib.sha256(password.encode()).digest())


def make_token(password: str, now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + SESSION_DAYS * 86400)
    sig = hmac.new(_key(password), str(exp).encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def token_ok(token: str | None, password: str) -> bool:
    if not token or "." not in token:
        return False
    exp, _, sig = token.partition(".")
    if not exp.isdigit() or int(exp) < time.time():
        return False
    good = hmac.new(_key(password), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good)


def too_many_fails(addr: str) -> bool:
    now = time.time()
    with _lock:
        recent = [t for t in _fails.get(addr, []) if now - t < FAIL_WINDOW_S]
        _fails[addr] = recent
        return len(recent) >= MAX_FAILS


def record_fail(addr: str) -> None:
    with _lock:
        _fails.setdefault(addr, []).append(time.time())


def clear_fails(addr: str) -> None:
    with _lock:
        _fails.pop(addr, None)
