from __future__ import annotations

import io
import json
import zipfile

import httpx

from likho.config import Config, RunRequest
from likho.engines import HttpEngine
from likho.recognition import Cue, EngineError, Result
from likho.store import Store, validate_choices
from likho.worker import Worker
from tests.test_core import sample, upload


def test_kaggle_batches_and_resumes_by_run_id(tmp_path):
    config = Config(directory=tmp_path, kaggle_notebook="owner/private", kaggle_batch_seconds=0,
                    retry_seconds=0, poll_seconds=0.02)
    store = Store(config)
    one, _, first = upload(store, sample(51), quality="best", preview=False)
    two, _, second = upload(store, sample(pitch=350), quality="best", preview=False)

    class FakeRunner:
        batches = []

        def run(self, work, batch_id, update, stopping):
            manifest = json.loads((work / "likho-manifest.json").read_text())
            items = manifest["tasks"]
            self.batches.append(items)
            assert batch_id == manifest["batch_id"] and batch_id.startswith("likho-")
            for item in items:
                with zipfile.ZipFile(work / item["archive"]) as archive:
                    assert archive.read(item["file"]).startswith(b"RIFF")
            results = {"unknown.99": Result("en", segments=[Cue(0, 1, "wrong note")]).pack()}
            for item in reversed(items):
                key = item["id"]
                if len(self.batches) == 1 and key == first + ".1":
                    continue
                message = "second note" if key.startswith(second) else "first note"
                results[key] = Result("en", words=[Cue(2.5 if key.endswith(".2") else 0.2,
                                                        2.8 if key.endswith(".2") else 0.5, message)]).pack()
            update({"batch_id": "another-batch", "results": results})
            update({"batch_id": batch_id, "results": results})
            return 20

    runner = FakeRunner()
    worker = Worker(store, kaggle_runner=runner)
    try:
        assert worker.tick()
        # Turn off immediate batching until both notes are waiting.
        assert store.run(first)["status"] == "waiting_for_gpu"
        second_claim = store.claim()[0]
        with worker._heartbeat([second_claim]):
            worker._run(second_claim)
        assert worker.tick()
        assert {item["id"].split(".")[0] for item in runner.batches[0]} == {first, second}
        assert store.note(two)["status"] == "done"
        assert store.run(second)["text"] == "second note"
        assert store.note(one)["status"] == "waiting_for_gpu"
        assert worker.tick()
        assert [item["id"] for item in runner.batches[1]] == [first + ".1"]
        assert store.run(first)["status"] == "done"
        assert store.run(first)["chunks_done"] == 3
        assert "second" not in store.run(first)["text"] and "wrong" not in store.run(first)["text"]
        assert store.run(first)["actual_engine"] == "kaggle"
    finally:
        worker.close()


def test_kaggle_failure_keeps_quick_preview_and_uses_local_better(tmp_path, monkeypatch):
    config = Config(directory=tmp_path, kaggle_notebook="owner/private", kaggle_batch_seconds=0,
                    retry_seconds=0)
    store = Store(config)
    note_id, _, run_id = upload(store, sample(), quality="best")

    class FailedRunner:
        def run(self, *args):
            raise EngineError("Kaggle would not start the session.", retry=False)

    worker = Worker(store, kaggle_runner=FailedRunner())
    monkeypatch.setattr(worker.local, "transcribe", lambda samples, job, model: Result(
        "en", segments=[Cue(0, 1, f"local {job['route_quality']}")])
    )
    try:
        assert worker.tick()
        note = store.note(note_id)
        preview = next(run for run in note["transcripts"] if run["quality"] == "quick")
        assert preview["status"] == "done" and note["shown_transcript_id"] == preview["id"]
        assert worker.tick() and worker.tick() and worker.tick()
        primary = store.run(run_id)
        assert primary["status"] == "done" and primary["actual_engine"] == "local"
        assert primary["text"] == "local better" and "Fallback" not in primary["text"]
        assert "Using Local Better" in primary["fallback_reason"]
        assert store.note(note_id)["shown_transcript_id"] == run_id
    finally:
        worker.close()


def test_kaggle_cap_skips_runner_before_upload(tmp_path):
    config = Config(directory=tmp_path, kaggle_notebook="owner/private", kaggle_daily_hours=0.01,
                    kaggle_batch_seconds=0)
    store = Store(config)
    _, _, run_id = upload(store, sample(), quality="best", preview=False)

    class NoSession:
        def run(self, *args):
            raise AssertionError("Daily cap must prevent the runner from starting")

    worker = Worker(store, kaggle_runner=NoSession())
    try:
        assert worker.tick() and worker.tick()
        run = store.run(run_id)
        assert run["status"] == "queued" and "daily Kaggle limit" in run["fallback_reason"]
    finally:
        worker.close()


def test_http_engine_formats_and_keys(tmp_path):
    config = Config(directory=tmp_path, openai_url="https://speech.example/v1", openai_key="test",
                    openai_translation_model="whisper-1", sarvam_key="example")

    def respond(request):
        body = request.read()
        assert b"RIFF" in body
        if request.url.host == "speech.example":
            assert request.headers["Authorization"] == "Bearer test"
            assert request.url.path == "/v1/audio/transcriptions"
            return httpx.Response(200, json={"text": "Hello", "language": "en"})
        assert request.headers["api-subscription-key"] == "example"
        if b"\r\ntranslate\r\n" in body:
            return httpx.Response(200, json={"transcript": "Hello"})
        assert b"\r\ntranslit\r\n" in body
        return httpx.Response(200, json={"transcript": "Namaste", "language_code": "hi-IN",
                                        "segments": [{"start": 0.0, "end": 0.3, "text": "Namaste"}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client, io.BytesIO(sample()) as buf:
        import wave

        with wave.open(buf) as wav:
            pcm = wav.readframes(wav.getnframes())
        engine = HttpEngine(config, client)
        native = engine.transcribe(pcm, {"route_engine": "openai", "translate": False, "language": "en"})
        mixed = engine.transcribe(pcm, {"route_engine": "sarvam", "translate": True, "language": "hinglish",
                                      "script": "roman"})
        assert native.segments == [Cue(0, 1, "Hello")]
        assert mixed.segments == [Cue(0, 0.3, "Namaste")]
        assert mixed.translated_segments == [Cue(0, 1, "Hello")]
