from __future__ import annotations

import base64
import json

from fastapi.testclient import TestClient

from likho.api import create_app
from likho.auth import Sessions
from likho.config import Config
from likho.push import Push, Subscription
from likho.store import Store
from likho.worker import Worker
from tests.test_core import sample, upload


def test_cookie_sessions_expire_on_password_reset_and_enforce_origin(tmp_path):
    config = Config(tmp_path)
    store = Store(config)
    sessions = Sessions(store)
    sessions.set_password("test only")
    origin = {"Origin": "https://likho.test"}
    with TestClient(create_app(config), base_url="https://likho.test") as browser:
        assert browser.get("/api/session").status_code == 401
        assert browser.post("/api/session", json={"password": "test only"}).status_code == 403
        logged_in = browser.post("/api/session", json={"password": "test only"}, headers=origin)
        assert logged_in.status_code == 204
        cookie_header = logged_in.headers["set-cookie"]
        assert all(flag in cookie_header for flag in ("HttpOnly", "Secure", "SameSite=lax"))
        assert browser.get("/api/session").json() == {"signed_in": True}
        assert browser.patch("/api/settings", json={"urgency": "now"},
                             headers={"Origin": "https://wrong.test"}).status_code == 403
        assert browser.patch("/api/settings", json={"urgency": "now"}, headers=origin).status_code == 200
        with store.connection() as db:
            assert db.execute("SELECT password_hash FROM password_auth").fetchone()[0].startswith("$argon2")
            token_hash = db.execute("SELECT token_hash FROM sessions").fetchone()[0]
            assert len(token_hash) == 64 and token_hash not in cookie_header
        with TestClient(create_app(config), base_url="https://likho.test", cookies=browser.cookies) as restarted:
            assert restarted.get("/api/session").status_code == 200
            assert restarted.delete("/api/session?all=true", headers=origin).status_code == 204
        assert browser.get("/api/session").status_code == 401
        for _ in range(5):
            assert browser.post("/api/session", json={"password": "wrong"}, headers=origin).status_code == 401
        limited = browser.post("/api/session", json={"password": "test only"}, headers=origin)
        assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
        sessions.set_password("other test")
        assert browser.post("/api/session", json={"password": "other test"}, headers=origin).status_code == 204


def test_push_outbox_sends_once_across_restart(tmp_path, monkeypatch):
    config = Config(tmp_path, fake=True)
    store = Store(config)
    push = Push(store)

    sub = Subscription(endpoint="https://fcm.googleapis.com/fcm/send/example",
                       keys={"p256dh": base64.urlsafe_b64encode(b"k" * 65).decode().rstrip("="),
                             "auth": base64.urlsafe_b64encode(b"a" * 16).decode().rstrip("=")})
    push.subscribe(sub)
    public = push.public_key()
    assert public and Push(Store(config)).public_key() == public
    note_id, _, run_id = upload(store, sample())
    worker = Worker(store)
    try:
        assert worker.tick()
        assert store.run(run_id)["status"] == "done"
        with store.connection() as db:
            row = db.execute("SELECT * FROM push_outbox").fetchone()
            assert row["sent_at"] is None and row["run_id"] == run_id
    finally:
        worker.close()

    deliveries = []
    monkeypatch.setattr(Push, "send", lambda self, row: deliveries.append(json.loads(row["payload"])))
    assert Push(Store(config)).tick()
    assert not Push(Store(config)).tick()
    assert deliveries == [{"run_id": run_id, "note_id": note_id, "filename": "note.wav", "status": "done"}]
