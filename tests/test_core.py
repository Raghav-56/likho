from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
import wave
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from likho.api import create_app
from likho.audio import RATE, Window, joined, romanize, summarize
from likho.config import Config, RunRequest
from likho.recognition import Cue, Result
from likho.store import Store, validate_choices
from likho.worker import Worker


def sample(seconds: int = 1, *, silent: bool = False, pitch: int = 300) -> bytes:
    pcm = np.zeros(seconds * RATE, dtype="<i2")
    if not silent:
        pcm[:] = np.sin(np.arange(len(pcm)) * (2 * np.pi * pitch / RATE)) * 1500
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        handle.writeframes(pcm.tobytes())
    return output.getvalue()


@pytest.fixture
def config(tmp_path):
    return Config(directory=tmp_path, fake=True, poll_seconds=0.02, lease_seconds=0.8, retry_seconds=0.01)


def upload(store: Store, data: bytes, name: str = "note.wav", **options):
    choices = validate_choices(store.config, store.defaults(), RunRequest(**options))
    return store.save(io.BytesIO(data), name, "audio/wav", choices)


def test_dedup_and_durability(config):
    from concurrent.futures import ThreadPoolExecutor

    store = Store(config)
    data = sample()
    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(lambda index: upload(store, data, f"clip-{index}.wav"), range(5)))
    ids = {note_id for note_id, _, _ in outcomes}
    assert len(ids) == 1
    assert sum(not duplicate for _, duplicate, _ in outcomes) == 1
    [note_id] = ids
    reopened = Store(config)
    assert reopened.original(note_id).read_bytes() == data
    assert len(reopened.note(note_id)["transcripts"]) == 1


def test_malformed_silent_and_too_large(config):
    config = replace(config, max_seconds=2, max_bytes=110_000)
    store = Store(config)
    files = [
        ("files", ("empty.wav", b"", "audio/wav")),
        ("files", ("corrupt.opus", b"not an audio file", "audio/ogg")),
        ("files", ("silent.wav", sample(silent=True), "audio/wav")),
        ("files", ("long.wav", sample(3), "audio/wav")),
        ("files", ("big.wav", b"x" * 110_001, "audio/wav")),
    ]
    with TestClient(create_app(config), headers={"Authorization": f"Bearer {config.token()}"}) as client:
        response = client.post("/api/notes", files=files)
        assert response.status_code == 202
        empty, corrupt, silent, long, big = response.json()["items"]
    assert empty["note"] is None and "empty" in empty["error"]
    assert big["note"] is None and "limit" in big["error"]
    worker = Worker(store)
    try:
        for row in (corrupt, silent, long):
            assert worker.tick()
            original = store.original(row["note"]["id"])
            assert original.is_file()
    finally:
        worker.close()
    for row, error in [(corrupt, "readable audio"), (silent, "silent"), (long, "longer")]:
        run = store.note(row["note"]["id"])["transcripts"][0]
        assert run["status"] == "failed"
        assert run["attempts"] == 1
        assert error in run["error"]


def test_api_preserves_transcripts_edits_and_exports(config):
    store = Store(config)
    worker = Worker(store)
    headers = {"Authorization": f"Bearer {config.token()}"}
    with TestClient(create_app(config)) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/api/notes").status_code == 401
        assert client.post("/api/notes", content=b"x").status_code == 401
        assert client.get("/api/settings", headers={"Authorization": "Bearer wrong"}).status_code == 401
        client.patch("/api/settings", json={"language": "hi", "script": "devanagari"}, headers=headers)
        data = sample()
        response = client.post("/api/notes", files={"files": ("first.wav", data, "audio/wav")}, headers=headers)
        [item] = response.json()["items"]
        note_id = item["note"]["id"]
        path = f"/api/notes/{note_id}"
        assert client.get(path + "/audio").status_code == 401
        region = client.get(path + "/audio", headers=headers | {"Range": "bytes=12-19"})
        assert region.status_code == 206 and region.content == data[12:20]
        assert worker.tick()
        first = client.get(path, headers=headers).json()["transcripts"][0]
        assert first["script"] == "devanagari"
        assert first["status"] == "done" and first["model_revision"]
        changed = client.patch(path + f'/transcripts/{first["id"]}', json={"text": "Hand edit"}, headers=headers)
        assert changed.status_code == 200
        rerun = client.post(path + "/rerun", json={"language": "hinglish", "script": "roman", "quality": "better",
                                                 "translate": True}, headers=headers)
        assert rerun.status_code == 202
        assert rerun.json()["shown_transcript_id"] == first["id"]
        assert worker.tick()
        final = client.get(path, headers=headers).json()
        new, original = final["transcripts"]
        assert final["shown_transcript_id"] == new["id"] != first["id"]
        assert original["text"] == first["text"] and original["edited_text"] == "Hand edit"
        assert new["script"] == "roman" and new["translation"] == "This is a test transcript."
        assert "pareekshan" in new["text"]
        assert client.get(path + "/export/txt", params={"transcript_id": first["id"]},
                          headers=headers).text == "Hand edit\n"
        assert "00:00:00,000 --> 00:00:01,000" in client.get(path + "/export/srt", headers=headers).text
        assert "WEBVTT\n\n1\n00:00:00.000" in client.get(path + "/export/vtt", headers=headers).text
        exported = client.get(path + "/export/json", params={"transcript_id": first["id"]}, headers=headers).json()
        assert exported["text"] == first["text"] and exported["edited_text"] == "Hand edit"
        assert client.get("/api/notes", params={"q": "hand edit"}, headers=headers).json()["items"][0]["id"] == note_id
        assert client.delete(path, headers=headers).status_code == 204
        assert client.get(path, headers=headers).status_code == 404
        assert not store.original(note_id).exists()
    worker.close()


def test_openai_wire_format(config):
    store = Store(config)
    stop = threading.Event()
    worker = Worker(store)

    def run():
        while not stop.wait(0.02):
            worker.tick()

    processing = threading.Thread(target=run)
    processing.start()
    try:
        with TestClient(create_app(config), headers={"Authorization": f"Bearer {config.token()}"}) as client:
            response = client.post(
                "/v1/audio/transcriptions", files={"file": ("clip.wav", sample(), "audio/wav")},
                data={"model": "whisper-1", "language": "en", "response_format": "verbose_json",
                      "timestamp_granularities[]": "segment"},
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["text"] == "This is a test transcript."
            assert payload["duration"] == 1
            assert payload["segments"] == [{"id": 0, "start": 0, "end": 1, "text": payload["text"]}]
    finally:
        stop.set()
        processing.join(5)
        worker.close()


def test_seam_keeps_words_with_jitter_and_intentional_repeats():
    windows = [Window(0, 26 * RATE, 0, 24 * RATE), Window(22 * RATE, 40 * RATE, 24 * RATE, 40 * RATE)]

    def words(seq, start):
        return [Cue(time - start, time - start + 0.16, word) for time, word in seq]

    for left_times, right_times in [
        ([(23.10, "we"), (23.55, "go"), (23.85, "go"), (24.15, "now")],
         [(23.15, "we"), (23.59, "go"), (24.03, "go"), (24.27, "now"), (24.61, "please")]),
        ([(23.10, "we"), (23.65, "go"), (24.02, "go"), (24.31, "now")],
         [(23.13, "we"), (23.68, "go"), (23.90, "go"), (24.28, "now"), (24.65, "please")]),
    ]:
        results = {0: Result("en", words(left_times, 0)), 1: Result("en", words(right_times, 22))}
        assert summarize(windows, results, "auto", False)["text"] == "we go go now please"
        captions = joined(windows, results)
        assert all(left.end <= right.start for left, right in zip(captions, captions[1:], strict=False))
    assert romanize("नमस्ते, मैं यहाँ हूँ। Keep this.") == "namaste, main yahaan hoon. Keep this."


def test_sigkill_worker_resumes_existing_chunk(config):
    store = Store(config)
    note_id, _, run_id = upload(store, sample(53))
    env = os.environ | {
        "LIKHO_DATA_DIR": str(config.directory), "LIKHO_FAKE": "1", "LIKHO_FAKE_DELAY": "0.7",
        "LIKHO_LEASE_SECONDS": "0.8", "LIKHO_RETRY_SECONDS": "0.01",
    }

    def wait_for(predicate, timeout=12):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            run = store.run(run_id)
            if predicate(run):
                return run
            time.sleep(0.02)
        pytest.fail(f"Timed out waiting for worker. Last run: {store.run(run_id)}")

    command = [sys.executable, "-m", "likho", "worker"]
    first = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
    try:
        halfway = wait_for(lambda item: item["chunks_done"] == 1 and item["status"] == "transcribing")
        assert halfway["chunks_total"] == 3
        first.kill()
        assert first.wait(timeout=5) == -9
    finally:
        if first.poll() is None:
            first.kill()
            first.wait()

    # A restarted worker must reuse checkpoint zero. Replacing it fails the transaction.
    with store.connection(write=True) as db:
        db.execute(
            """CREATE TRIGGER keep_first_chunk BEFORE UPDATE ON chunks WHEN OLD.chunk_index=0
               BEGIN SELECT RAISE(ABORT, 'rewrote the saved checkpoint'); END"""
        )
        first_checkpoint = db.execute(
            "SELECT result FROM chunks WHERE run_id=? AND chunk_index=0", (run_id,)
        ).fetchone()[0]
    second = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
    try:
        run = wait_for(lambda item: item["status"] in ("done", "failed"))
        assert run["status"] == "done" and run["chunks_done"] == 3
        assert run["attempts"] == 2
        assert run["text"].count("This is a test transcript.") == 3
        with store.connection() as db:
            assert json.loads(first_checkpoint)["segments"]
            assert db.execute("SELECT count(*) FROM chunks WHERE run_id=?", (run_id,)).fetchone()[0] == 3
        assert store.original(note_id).is_file()
    finally:
        second.terminate()
        second.wait(timeout=6)
