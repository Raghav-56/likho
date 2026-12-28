from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import tempfile
import time
from threading import Event
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pydantic import BaseModel, ConfigDict, Field
from pywebpush import WebPushException, webpush

from .config import fsync_directory
from .store import Store

LOG = logging.getLogger(__name__)
PUSH_HOSTS = frozenset({
    "fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com",
    "web.push.apple.com", "notify.windows.com",
})


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=128)
    auth: str = Field(max_length=64)


class Subscription(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    endpoint: str = Field(max_length=2048)
    keys: PushKeys
    expiration_time: float | None = Field(None, alias="expirationTime")


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=2048)


class VendorSession(requests.Session):
    def post(self, url, **kwargs):
        return super().post(url, allow_redirects=False, **kwargs)


def _validate_endpoint(endpoint: str) -> None:
    url = urlsplit(endpoint)
    host = url.hostname
    if (url.scheme != "https" or url.port not in (None, 443) or url.username or url.password or url.fragment
        or not host or (host not in PUSH_HOSTS and not host.endswith((".push.apple.com", ".notify.windows.com")))):
        raise ValueError("This browser's push endpoint is not supported.")


def _length(encoded: str) -> int:
    return len(base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True))


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


class Push:
    def __init__(self, store: Store):
        self.store = store
        self.path = store.root / "vapid.pem"

    def public_key(self) -> str:
        if not self.path.is_file():
            keys = Vapid()
            keys.generate_keys()
            with tempfile.NamedTemporaryFile(dir=self.store.root) as pending:
                pending.write(keys.private_pem())
                pending.flush()
                os.fsync(pending.fileno())
                try:
                    os.link(pending.name, self.path)
                except FileExistsError:
                    pass
                fsync_directory(self.store.root)
        public = Vapid.from_file(str(self.path)).public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return _base64url(public)

    def subscribe(self, subscription: Subscription, session_hash: str | None = None) -> None:
        try:
            _validate_endpoint(subscription.endpoint)
            if _length(subscription.keys.p256dh) != 65 or _length(subscription.keys.auth) != 16:
                raise ValueError("The browser supplied an invalid push key.")
        except (ValueError, TypeError) as exc:
            raise ValueError("The push subscription is invalid or uses an unsupported push service.") from exc
        expires = subscription.expiration_time
        with self.store.connection(write=True) as db:
            db.execute(
                """INSERT INTO push_subscriptions(endpoint,p256dh,auth,expires_at,session_hash) VALUES (?,?,?,?,?)
                   ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh,
                   auth=excluded.auth, expires_at=excluded.expires_at,
                   session_hash=excluded.session_hash""",
                (subscription.endpoint, subscription.keys.p256dh, subscription.keys.auth,
                 expires / 1000 if expires else None, session_hash),
            )

    def remove(self, endpoint: str) -> None:
        with self.store.connection(write=True) as db:
            db.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))

    def send(self, row: dict) -> None:
        _validate_endpoint(row["endpoint"])
        self.public_key()
        subscription = {"endpoint": row["endpoint"], "keys": {"p256dh": row["p256dh"], "auth": row["auth"]}}
        # Coalesce duplicate pending notifications if a worker dies after the provider accepted a push.
        topic = _base64url(hashlib.sha256(row["run_id"].encode()).digest()[:18])
        with VendorSession() as session:
            webpush(subscription_info=subscription, data=row["payload"], vapid_private_key=str(self.path),
                    vapid_claims={"sub": self.store.config.push_subject},
                    ttl=86400, headers={"Topic": topic}, timeout=12, requests_session=session)

    def tick(self) -> bool:
        now = time.time()
        with self.store.connection() as db:
            row = db.execute(
                """SELECT p.*,s.p256dh,s.auth FROM push_outbox p JOIN push_subscriptions s
                   ON p.endpoint=s.endpoint WHERE p.sent_at IS NULL AND p.ready_at<=?
                   AND p.attempts<6 AND (s.expires_at IS NULL OR s.expires_at>?)
                   AND (s.session_hash IS NULL OR EXISTS (
                      SELECT 1 FROM sessions WHERE token_hash=s.session_hash AND expires_at>?))
                   ORDER BY p.ready_at LIMIT 1""",
                (now, now, now),
            ).fetchone()
        if not row:
            return False
        try:
            self.send(dict(row))
        except WebPushException as exc:
            if exc.response is not None and exc.response.status_code in (404, 410):
                self.remove(row["endpoint"])
            else:
                self._retry(row, type(exc).__name__)
        except Exception as exc:
            self._retry(row, type(exc).__name__)
        else:
            with self.store.connection(write=True) as db:
                db.execute("UPDATE push_outbox SET sent_at=? WHERE run_id=? AND endpoint=?",
                           (time.time(), row["run_id"], row["endpoint"]))
        return True

    def _retry(self, row, kind: str) -> None:
        LOG.warning("A push could not be sent (%s).", kind)
        with self.store.connection(write=True) as db:
            db.execute(
                """UPDATE push_outbox SET attempts=attempts+1,ready_at=?
                   WHERE run_id=? AND endpoint=? AND sent_at IS NULL""",
                (time.time() + 30 * 2 ** row["attempts"], row["run_id"], row["endpoint"]),
            )

    def loop(self, stopping: Event) -> None:
        while not stopping.is_set():
            try:
                if not self.tick():
                    stopping.wait(2)
            except Exception as exc:
                LOG.warning("Push delivery will retry after %s.", type(exc).__name__)
                stopping.wait(5)


def enqueue_push(db, run_id: str, status: str, now: float) -> None:
    row = db.execute(
        """SELECT r.note_id, n.filename FROM runs r JOIN notes n ON n.id=r.note_id
           WHERE r.id=? AND (r.preview_for IS NULL OR r.urgency='now')""",
        (run_id,),
    ).fetchone()
    if row:
        payload = json.dumps({"run_id": run_id, "note_id": row["note_id"], "filename": row["filename"],
                              "status": status}, ensure_ascii=False)
        db.execute(
            """INSERT OR IGNORE INTO push_outbox(run_id,endpoint,payload,ready_at)
               SELECT ?,endpoint,?,? FROM push_subscriptions WHERE expires_at IS NULL OR expires_at>?""",
            (run_id, payload, now, now),
        )
