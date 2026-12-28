from __future__ import annotations

import hashlib
import math
import secrets
import time
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from starlette.datastructures import Headers

from .store import Store

SESSION_COOKIE = "likho_session"
SESSION_SECONDS = 30 * 24 * 60 * 60
ATTEMPT_WINDOW = 300
ATTEMPT_LIMIT = 5
MAX_PASSWORD_BYTES = 1024
HASHER = PasswordHasher()


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same_origin(scope: dict) -> bool:
    headers = Headers(scope=scope)
    try:
        origin = urlsplit(headers.get("origin", ""))
        host = urlsplit(f"{scope['scheme']}://{headers.get('host', '')}")
        if origin.scheme != host.scheme or origin.scheme not in ("http", "https"):
            return False
        if not origin.hostname or origin.username or origin.password or origin.path or origin.query or origin.fragment:
            return False
        default_port = 443 if origin.scheme == "https" else 80
        return origin.hostname == host.hostname and (origin.port or default_port) == (host.port or default_port)
    except ValueError:
        return False


class Sessions:
    def __init__(self, store: Store):
        self.store = store

    def set_password(self, password: str) -> None:
        if not (1 <= len(password.encode()) <= MAX_PASSWORD_BYTES) or not password.strip():
            raise ValueError("Enter a password between 1 and 1,024 bytes.")
        encoded = HASHER.hash(password)
        with self.store.connection(write=True) as db:
            db.execute("INSERT INTO password_auth VALUES (1, ?) "
                       "ON CONFLICT(id) DO UPDATE SET password_hash=excluded.password_hash", (encoded,))
            db.execute("DELETE FROM sessions")
            db.execute("DELETE FROM push_subscriptions")
            db.execute("DELETE FROM signin_attempts")

    def sign_in(self, password: str, source: str) -> str | None:
        now = time.time()
        with self.store.connection(write=True) as db:
            db.execute("DELETE FROM signin_attempts WHERE attempted_at <= ?", (now - ATTEMPT_WINDOW,))
            source_count, oldest = db.execute(
                "SELECT count(*), min(attempted_at) FROM signin_attempts WHERE source=?", (source,)
            ).fetchone()
            total, global_oldest = db.execute("SELECT count(*), min(attempted_at) FROM signin_attempts").fetchone()
            if source_count >= ATTEMPT_LIMIT or total >= ATTEMPT_LIMIT * 10:
                since = oldest if source_count >= ATTEMPT_LIMIT else global_oldest
                raise RateLimited(max(1, math.ceil(since + ATTEMPT_WINDOW - now)))
            attempt = db.execute("INSERT INTO signin_attempts(source,attempted_at) VALUES (?,?)", (source, now)).lastrowid
            row = db.execute("SELECT password_hash FROM password_auth WHERE id=1").fetchone()
        if not row or not password or len(password.encode()) > MAX_PASSWORD_BYTES:
            return None
        try:
            HASHER.verify(row["password_hash"], password)
        except (VerifyMismatchError, VerificationError):
            return None
        token = secrets.token_urlsafe(32)
        with self.store.connection(write=True) as db:
            current = db.execute("SELECT password_hash FROM password_auth WHERE id=1").fetchone()
            if not current or current["password_hash"] != row["password_hash"]:
                return None
            db.execute("DELETE FROM signin_attempts WHERE id=?", (attempt,))
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            db.execute("INSERT INTO sessions VALUES (?,?)", (token_hash(token), now + SESSION_SECONDS))
        return token

    def valid(self, token: str) -> bool:
        if not token.isascii() or not 40 <= len(token) <= 64:
            return False
        with self.store.connection() as db:
            return db.execute(
                "SELECT 1 FROM sessions WHERE token_hash=? AND expires_at>?", (token_hash(token), time.time())
            ).fetchone() is not None

    def revoke(self, token: str | None, *, all_sessions: bool = False) -> None:
        with self.store.connection(write=True) as db:
            if all_sessions:
                db.execute("DELETE FROM sessions")
                db.execute("DELETE FROM push_subscriptions")
            elif token:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
