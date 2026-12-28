"""One test per defect found by the review of 29 December 2026."""

from __future__ import annotations

import asyncio
import fcntl
import json
import time
import zipfile
from dataclasses import replace
from datetime import datetime
from threading import Event, Thread

import httpx
import pytest
from fastapi.testclient import TestClient

from likho import kaggle
from likho.api import create_app
from likho.audio import RATE, Window, summarize
from likho.auth import Sessions, token_hash
from likho.config import Config, RunRequest
from likho.kaggle import ComputeRunner
from likho.queueing import batch_start
from likho.recognition import Cue, EngineError, Result
from likho.store import Store, validate_choices
from likho.telegram import Bot
from likho.worker import Worker, run_lane
from tests.test_core import sample, upload
from tests.test_schedule import wait_for

SAID = "मेरा ऑर्डर"


@pytest.fixture
def config(tmp_path):
    return Config(directory=tmp_path, kaggle_notebook="owner/private", kaggle_batch_seconds=0,
                  retry_seconds=0, poll_seconds=0.02)


class Session:
    """Stands in for ComputeRunner. `during` runs while the batch is open."""

    def __init__(self, during=None, *, answer=True):
        self.during, self.answer, self.batches = during, answer, []

    def run(self, work, batch_id, update, stopping, *, wanted, settle):
        tasks = json.loads((work / "likho-manifest.json").read_text())["tasks"]
        self.batches.append([task["id"] for task in tasks])
        if self.during:
            self.during(work, tasks, update, batch_id, wanted)
        elif self.answer:
            update({"batch_id": batch_id, "results": {
                task["id"]: Result("hi", segments=[Cue(0, 1, SAID)]).pack() for task in tasks}})
        settle(30)


def lane(store, runner):
    return Worker(store, kaggle_runner=runner)


@pytest.mark.parametrize("remove", ["cancel", "delete"])
def test_removed_audio_is_withdrawn_before_upload(config, remove):
    store = Store(config)
    gone, _, gone_run = upload(store, sample(), quality="best", preview=False)
    kept, _, kept_run = upload(store, sample(pitch=500), quality="best", preview=False)
    seen = {}

    def during(work, tasks, update, batch_id, wanted):
        assert wanted()
        store.cancel(gone, gone_run) if remove == "cancel" else store.delete(gone)
        assert wanted()
        for task in tasks:
            with zipfile.ZipFile(work / task["archive"]) as archive:
                seen[task["id"].split(".")[0]] = archive.namelist()
        store.cancel(kept, kept_run)
        assert not wanted()

    worker = lane(store, Session(during))
    assert worker.tick(gpu=True)
    assert seen == {gone_run: [], kept_run: [kept_run + ".0.wav"]}
    worker.close()


def test_note_removed_during_preparation_is_never_staged(config):
    store = Store(config)
    first, _, first_run = upload(store, sample(), quality="best", preview=False)
    _, _, second_run = upload(store, sample(pitch=500), quality="best", preview=False)
    runner = Session()
    worker = lane(store, runner)
    decode = worker.decode_job

    def decoding(job, destination):
        if job["id"] == second_run:
            store.cancel(first, first_run)
        return decode(job, destination)

    worker.decode_job = decoding
    assert worker.tick(gpu=True)
    assert runner.batches == [[second_run + ".0"]]
    assert store.run(first_run)["status"] == "cancelled" and store.run(second_run)["status"] == "done"
    worker.close()


def test_partial_text_survives_a_failed_fallback(config, monkeypatch):
    store = Store(replace(config, max_attempts=1))
    note_id, _, run_id = upload(store, sample(20), quality="best", language="hi", preview=False)

    def during(work, tasks, update, batch_id, wanted):
        update({"batch_id": batch_id, "results": {tasks[0]["id"]: Result("hi", segments=[Cue(0, 1, SAID)]).pack()}})
        raise EngineError("The session ended.", retry=False)

    worker = lane(store, Session(during))
    assert worker.tick(gpu=True)
    assert store.run(run_id)["text"] == SAID

    def broken(samples, job, model):
        assert store.run(run_id)["text"] == SAID
        raise EngineError("The model stopped.", retry=False)

    monkeypatch.setattr(worker.local, "transcribe", broken)
    while worker.tick(gpu=False):
        pass
    run = store.run(run_id)
    assert run["status"] == "failed" and run["text"] == SAID
    assert (run["chunks_done"], run["chunks_total"], run["actual_engine"]) == (1, 2, "kaggle")
    assert run["segments"] and run["detected_language"] == "hi"
    assert store.note(note_id)["transcripts"][0]["error"]
    worker.close()


def test_open_session_is_cancelled_while_idle(config, monkeypatch):
    store = Store(config)
    monkeypatch.setattr("likho.worker.CLEANUP_SECONDS", 0.02)
    tries = []
    monkeypatch.setattr(ComputeRunner, "recover", lambda self: tries.append(1) or len(tries) >= 3)
    worker = Worker(store)
    thread = Thread(target=run_lane, args=(worker, True))
    thread.start()
    try:
        wait_for(lambda: len(tries) >= 3, 5)
    finally:
        worker.stopping.set()
        thread.join(5)
        worker.close()


def test_recovery_reports_a_session_it_could_not_cancel(config, monkeypatch):
    store = Store(config)
    runner = ComputeRunner(config)
    assert runner.recover()
    sessions = runner.state / "kaggle-compute/sessions"
    sessions.mkdir(parents=True)
    (sessions / "123.json").write_text("{}")
    monkeypatch.setattr(kaggle, "_bounded", lambda *args: 1)
    monkeypatch.setattr(ComputeRunner, "_launch", staticmethod(lambda work: Finished(kaggle._supervise(work))))
    assert not runner.recover()
    monkeypatch.setattr(kaggle, "_bounded", lambda *args: (sessions / "123.json").unlink() or 0)
    assert runner.recover()
    assert store


class Finished:
    def __init__(self, code):
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_no_gpu_time_is_charged_when_nothing_started(config, tmp_path, monkeypatch):
    store = Store(replace(config, kaggle_project=tmp_path / "missing"))
    _, _, run_id = upload(store, sample(), quality="best", preview=False)
    worker = Worker(store)
    assert worker.tick(gpu=True)
    assert "missing" in store.run(run_id)["fallback_reason"]
    assert store.queue()["gpu"]["hours_left_today"] == 2
    worker.close()

    project = tmp_path / "project/.venv/bin"
    project.mkdir(parents=True)
    (project / "kaggle-compute").touch()
    monkeypatch.setattr(kaggle, "_bounded", lambda *args: 1)
    monkeypatch.setattr(ComputeRunner, "_launch", staticmethod(lambda work: Finished(kaggle._supervise(work))))
    settled = []
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(EngineError, match="private"):
        ComputeRunner(replace(config, kaggle_project=tmp_path / "project")).run(
            work, "likho-x", print, Event(), wanted=lambda: True, settle=settled.append)
    assert settled == [0]


def test_urgent_note_fills_the_session_first(config, monkeypatch):
    monkeypatch.setattr(kaggle, "GPU_SESSION_CHUNKS", 4)
    store = Store(config)
    _, _, day = upload(store, sample(35), quality="best", urgency="day", preview=False)
    _, _, now = upload(store, sample(36, pitch=500), quality="best", urgency="now", preview=False)
    runner = Session()
    worker = lane(store, runner)
    assert worker.tick(gpu=True)
    order = [task.split(".")[0] for task in runner.batches[0]]
    assert len(order) == 4 and order == sorted(order, key=lambda run: run != now)
    assert store.run(now)["status"] == "done"
    left = store.run(day)
    assert left["status"] == "waiting_for_gpu" and left["attempts"] <= 1
    worker.close()


def test_full_session_that_fails_costs_the_waiting_note_nothing(config, monkeypatch):
    monkeypatch.setattr(kaggle, "GPU_SESSION_CHUNKS", 1)
    store = Store(config)
    _, _, now = upload(store, sample(), quality="best", urgency="now", preview=False)
    _, _, day = upload(store, sample(pitch=500), quality="best", urgency="day", preview=False)

    def during(*args):
        raise EngineError("No GPU today.", retry=False)

    worker = lane(store, Session(during))
    assert worker.tick(gpu=True)
    assert store.run(now)["fallback_reason"]
    assert store.run(day)["fallback_reason"] is None and store.run(day)["attempts"] == 0
    worker.close()


def test_forecast_counts_every_session_a_long_note_needs(config):
    row = {"route_engine": "kaggle", "route_quality": "best", "urgency": "hour", "ready_at": 0, "due_at": 10_000,
           "duration_seconds": 1300, "size_bytes": 1, "chunks_total": 130, "chunks_done": 0, "language": "hi"}
    waiting = replace(config, kaggle_batch_seconds=20)
    assert batch_start(waiting, [row], 100) == 100
    short = row | {"duration_seconds": 100, "chunks_total": 10}
    assert batch_start(waiting, [short], 100) == 10_000 - 300 - 5 - 54
    store = Store(config)
    note_id, _, run_id = upload(store, sample(), quality="best", preview=False)
    ready = []
    for chunks in (90, 100):
        with store.connection(write=True) as db:
            db.execute("UPDATE notes SET duration_seconds=1000 WHERE id=?", (note_id,))
            db.execute("UPDATE runs SET chunks_total=? WHERE id=?", (chunks, run_id))
            forecast = store._forecast(db)[0][run_id]["estimated_ready_at"]
        ready.append(datetime.fromisoformat(forecast).timestamp())
    assert 299 < ready[1] - ready[0] < 302


def test_letters_chosen_after_the_last_chunk_are_used(tmp_path):
    config = Config(directory=tmp_path, fake=True, poll_seconds=0.02)
    store = Store(config)
    worker = Worker(store)
    note_id, _, run_id = upload(store, sample(30), language="hi", quality="quick")
    finish = store.finish

    def switch_first(job):
        assert store.change_script(note_id, run_id, "roman")
        finish(job)

    store.finish = switch_first
    assert worker.tick()
    run = store.run(run_id)
    assert run["status"] == "done" and run["script"] == run["requested_script"] == "roman"
    assert "parikshan" in run["text"]
    worker.close()


def test_rerun_for_letters_covers_the_preview_and_a_cancelled_run_refuses(tmp_path):
    config = Config(directory=tmp_path, fake=True, kaggle_batch_seconds=0)
    store = Store(config)
    worker = Worker(store)
    note_id, _, best = upload(store, sample(30), language="hinglish", quality="best")
    assert worker.tick(gpu=False) and worker.tick(gpu=True)
    choices = validate_choices(config, store.defaults(), RunRequest(language="hinglish", quality="best", script="roman"))
    assert store.rerun(note_id, choices) == best
    assert all("parikshan" in run["text"] for run in store.note(note_id)["transcripts"])

    other, _, waiting = upload(store, sample(pitch=700), language="hinglish", quality="best")
    assert worker.tick(gpu=False) and store.cancel(other, waiting)
    before = store.note(other)["transcripts"]
    assert store.change_script(other, waiting, "roman") is False
    assert store.note(other)["transcripts"] == before
    worker.close()


def test_deleted_audio_is_removed_after_a_crash(config, monkeypatch):
    store = Store(config)
    note_id, _, _ = upload(store, sample())
    kept, _, _ = upload(store, sample(pitch=500))
    monkeypatch.setattr(store, "remove_files", lambda: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        store.delete(note_id)
    assert store.original(note_id).exists()
    Store(config).remove_files()
    assert not store.original(note_id).exists() and store.original(kept).exists()
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM removals").fetchone()


def test_gpu_audio_from_a_killed_worker_is_removed_once_its_supervisor_ends(config):
    store = Store(config)
    runner = ComputeRunner(config)
    left = store.scratch / "gpu-old"
    left.mkdir()
    (left / "note.wav").write_bytes(b"private")
    with (runner.state / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        runner.clear_workspaces(store.scratch)
        assert left.exists()
    runner.clear_workspaces(store.scratch)
    assert not left.exists()


SUBSCRIPTION = {"endpoint": "https://fcm.googleapis.com/fcm/send/example",
                "keys": {"p256dh": "a2tr" * 21 + "a2s", "auth": "YWFh" * 5 + "YQ"}}


@pytest.mark.parametrize("path", ["/api/session", "/api/session?all=true", "password"])
def test_signing_out_ends_notifications(tmp_path, path):
    config = Config(tmp_path, fake=True)
    store = Store(config)
    sessions = Sessions(store)
    sessions.set_password("test only")
    origin = {"Origin": "https://likho.test"}
    worker = Worker(store)
    with TestClient(create_app(config), base_url="https://likho.test", headers=origin) as browser:
        browser.post("/api/session", json={"password": "test only"})
        assert browser.post("/api/push/subscriptions", json=SUBSCRIPTION).status_code == 204
        upload(store, sample())
        assert worker.tick()
        with store.connection() as db:
            assert db.execute("SELECT count(*) FROM push_outbox").fetchone()[0] == 1
        if path == "password":
            sessions.set_password("changed")
        else:
            assert browser.delete(path).status_code == 204
        upload(store, sample(pitch=600))
        assert worker.tick()
        with store.connection() as db:
            assert db.execute("SELECT count(*) FROM push_outbox").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM push_subscriptions").fetchone()[0] == 0
    worker.close()


def test_old_database_gains_the_new_columns(tmp_path):
    config = Config(tmp_path, fake=True)
    store = Store(config)
    _, _, run_id = upload(store, sample())
    with store.connection(write=True) as db:
        db.execute("ALTER TABLE runs DROP COLUMN earlier")
        db.execute("DROP TABLE push_outbox")
        db.execute("DROP TABLE push_subscriptions")
        db.execute("CREATE TABLE push_subscriptions "
                   "(endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, expires_at REAL)")
        db.execute("INSERT INTO push_subscriptions VALUES ('https://fcm.googleapis.com/x','a','b',NULL)")
    store = Store(config)
    with store.connection(write=True) as db:
        db.execute("INSERT INTO sessions VALUES ('hash', ?)", (time.time() + 60,))
        db.execute("UPDATE push_subscriptions SET session_hash='hash'")
        db.execute("DELETE FROM sessions")
        assert not db.execute("SELECT 1 FROM push_subscriptions").fetchone()
    worker = Worker(store)
    assert worker.tick() and store.run(run_id)["status"] == "done"
    worker.close()


def test_event_stream_ends_with_its_session(tmp_path):
    config = Config(tmp_path, fake=True, poll_seconds=0.01)
    store = Store(config)
    sessions = Sessions(store)
    sessions.set_password("test only")
    token = sessions.sign_in("test only", "here")
    assert token and token_hash(token)
    app = create_app(config)
    sent = []

    async def listen():
        async def receive():
            await asyncio.sleep(30)

        async def send(message):
            sent.append(message)
            if len(sent) == 2:
                sessions.revoke(None, all_sessions=True)
                upload(store, sample())

        await asyncio.wait_for(app({
            "type": "http", "method": "GET", "path": "/api/events", "raw_path": b"/api/events", "query_string": b"",
            "headers": [(b"cookie", f"likho_session={token}".encode()), (b"host", b"likho.test")],
            "scheme": "https", "http_version": "1.1", "server": ("likho.test", 443), "client": ("x", 1),
        }, receive, send), 5)

    asyncio.run(listen())
    body = b"".join(message.get("body", b"") for message in sent)
    assert sent[0]["status"] == 200 and b"connected" in body and b"event: change" not in body


@pytest.mark.parametrize("words", [[Cue(0.4, 0.4, "hello")], [Cue(float("nan"), 1, "lost")], [Cue(1, 1, "hello")]])
def test_words_without_length_do_not_empty_the_transcript(words):
    window = Window(start=0, end=RATE, core_start=0, core_end=RATE)
    result = Result("en", words=words, segments=[Cue(0, 1, "hello")])
    assert summarize([window], {0: result}, "auto", False)["text"] == "hello"


def test_telegram_never_sends_a_hand_edit(config):
    store = Store(replace(config, telegram_token="1:x", telegram_users=(7,)))
    note_id, _, run_id = upload(store, sample())
    with store.connection(write=True) as db:
        db.execute("UPDATE runs SET status='done', text='heard' WHERE id=?", (run_id,))
        db.execute("INSERT INTO telegram_inbox(update_id,chat_id,note_id,run_id) VALUES(1,7,?,?)", (note_id, run_id))
    store.edit(note_id, run_id, "private correction")
    sent = []

    def respond(request):
        sent.append(request.read().decode())
        return httpx.Response(200, json={"ok": True, "result": {}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        Bot(store.config, store, client).reply()
    assert len(sent) == 1 and "heard" in sent[0] and "private" not in sent[0]
