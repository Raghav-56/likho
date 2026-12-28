from __future__ import annotations

import errno
import threading
import time

from likho.config import Config
from likho.recognition import Cue, Result
from likho.store import Store
from likho.worker import Worker, run_lane
from tests.test_core import sample, upload


def wait_for(probe, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if probe():
            return
        time.sleep(0.02)
    raise AssertionError("Condition did not become true before timeout")


def test_local_run_finishes_while_gpu_lane_is_blocked(tmp_path):
    config = Config(tmp_path, fake=True, kaggle_notebook="owner/private", poll_seconds=0.02,
                    kaggle_batch_seconds=0)
    store = Store(config)
    _, _, best = upload(store, sample(), engine="kaggle", quality="best", urgency="now", preview=False)
    running = threading.Event()
    release = threading.Event()

    class HoldingRunner:
        def run(self, work, batch_id, update, stopping, *, wanted, settle):
            running.set()
            assert release.wait(5)
            update({"batch_id": batch_id, "results": {best + ".0": Result("en", [Cue(0, 1, "GPU")]).pack()}})
            settle(4)

    worker = Worker(store, kaggle_runner=HoldingRunner())
    gpu = threading.Thread(target=run_lane, args=(worker, True))
    gpu.start()
    try:
        assert running.wait(5)
        _, _, now = upload(store, sample(pitch=600), urgency="now")
        assert worker.tick(gpu=False)
        assert store.run(now)["status"] == "done"
        assert store.run(best)["status"] == "waiting_for_gpu"
        release.set()
        wait_for(lambda: store.run(best)["status"] == "done")
    finally:
        release.set()
        worker.stopping.set()
        gpu.join(6)
        worker.close()


def test_day_run_yields_to_hour_and_now_and_ages_without_starvation(tmp_path):
    config = Config(tmp_path, fake=True, fake_delay=0.28, poll_seconds=0.02)
    store = Store(config)
    _, _, day = upload(store, sample(94), urgency="day")
    worker = Worker(store)
    lane = threading.Thread(target=run_lane, args=(worker, False))
    lane.start()
    try:
        wait_for(lambda: store.run(day)["chunks_done"] == 1)
        _, _, hour = upload(store, sample(pitch=410), urgency="hour")
        wait_for(lambda: store.run(hour)["status"] == "done")
        assert store.run(day)["status"] in ("queued", "preparing", "transcribing")
        _, _, now = upload(store, sample(pitch=610), urgency="now")
        wait_for(lambda: store.run(now)["status"] == "done")
        assert store.run(day)["chunks_done"] < store.run(day)["chunks_total"]
        with store.connection(write=True) as db:
            db.execute("UPDATE runs SET due_at=? WHERE id=?", (time.time() - 1, day))
        pending = [upload(store, sample(pitch=810 + i), urgency="now")[2] for i in range(3)]
        wait_for(lambda: store.run(day)["status"] == "done")
        assert store.run(day)["attempts"] == 1
        assert any(store.run(run)["status"] != "done" for run in pending)
    finally:
        worker.stopping.set()
        lane.join(6)
        worker.close()


def test_latest_safe_start_batches_waiting_runs_and_recovers_lane_error(tmp_path, monkeypatch):
    config = Config(tmp_path, kaggle_notebook="owner/private", poll_seconds=0.02, kaggle_batch_size=4)
    store = Store(config)
    _, _, first = upload(store, sample(), quality="best", urgency="day", preview=False)
    _, _, later = upload(store, sample(pitch=600), quality="best", urgency="day", preview=False)
    calls = []

    class Runner:
        def run(self, work, batch_id, update, stopping, *, wanted, settle):
            calls.append(batch_id)
            update({"batch_id": batch_id, "results": {
                run + ".0": Result("en", [Cue(0, 1, "Ready")]).pack() for run in (first, later)
            }})
            settle(6)

    worker = Worker(store, kaggle_runner=Runner())
    actual_tick = worker.tick
    assert not actual_tick(gpu=True)
    attempts = []

    def tick(*, gpu):
        attempts.append(gpu)
        if len(attempts) == 1:
            raise OSError(errno.ENOSPC, "No space left for staging")
        return actual_tick(gpu=gpu)

    monkeypatch.setattr(worker, "tick", tick)
    with store.connection(write=True) as db:
        db.execute("UPDATE runs SET due_at=? WHERE id=?", (time.time() + 290, first))
    lane = threading.Thread(target=run_lane, args=(worker, True))
    lane.start()
    try:
        wait_for(lambda: store.run(later)["status"] == "done")
        assert store.run(first)["status"] == "done"
        assert len(calls) == 1
        assert len(attempts) > 1
        assert store.queue()["lanes_seen_at"]["kaggle"]
    finally:
        worker.stopping.set()
        lane.join(6)
        worker.close()


def test_notes_shared_in_a_row_use_one_gpu_session(tmp_path):
    from likho.queueing import batch_start

    config = Config(directory=tmp_path, fake=True, kaggle_batch_seconds=20)

    def note(arrived):
        return {"route_engine": "fake", "route_quality": "best", "urgency": "now", "ready_at": arrived,
                "due_at": arrived + 300, "duration_seconds": 30, "size_bytes": 1, "chunks_total": None,
                "chunks_done": 0, "language": "hi", "route_variant": 0}

    assert batch_start(config, [note(1000)], 1000) == 1020
    assert batch_start(config, [note(1000), note(1015)], 1016) == 1035
    assert batch_start(config, [note(1000), note(1030), note(1055)], 1056) == 1060
