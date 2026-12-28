from __future__ import annotations

import errno
import fcntl
import logging
import shutil
import signal
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event, Lock, Thread

import httpx

from .audio import Audio, AudioError, Window, decode, summarize
from .config import Config, Model
from .engines import FakeEngine, HttpEngine, Interrupted, LocalEngine
from .push import Push
from .recognition import EngineError, Result, invalid_output
from .store import LeaseLost, Store

LOG = logging.getLogger(__name__)
LANGUAGE_WINDOWS = 3
CLEANUP_SECONDS = 60


class Worker:
    def __init__(self, store: Store, stopping: Event | None = None, *, kaggle_runner=None,
                 http_client: httpx.Client | None = None):
        self.store = store
        self.config = store.config
        self.stopping = stopping or Event()
        self.local = LocalEngine(self.config, self.stopping)
        self.detector = LocalEngine(self.config, self.stopping)
        self.detecting = Lock()  # Both lanes use the one detector.
        self.fake = FakeEngine(self.config, self.stopping)
        self.client = http_client or httpx.Client(timeout=httpx.Timeout(90, connect=10))
        self.http = HttpEngine(self.config, self.client)
        self.kaggle_runner = kaggle_runner

    def close(self) -> None:
        self.local.close()
        self.detector.close()
        self.client.close()

    @contextmanager
    def _heartbeat(self, runs: list[dict], lane: str | None = None):
        finished = Event()

        def pulse():
            interval = max(0.05, self.config.lease_seconds / 3)
            while not finished.wait(interval):
                try:
                    self.store.heartbeat(runs, lane)
                except Exception as exc:
                    LOG.warning("Could not renew Run leases (%s).", type(exc).__name__)

        thread = Thread(target=pulse, name="likho-heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            finished.set()
            thread.join()

    @contextmanager
    def _handle_failure(self, job: dict, *, gpu: bool = False):
        try:
            yield
        except LeaseLost:
            LOG.info("Stopped work on a job whose lease ended.")
        except Exception as exc:
            try:
                if isinstance(exc, Interrupted):
                    self.store.yield_claim(job, gpu=gpu)
                elif isinstance(exc, AudioError):
                    self.store.fail(job, str(exc), retry=False, fallback=False)
                elif isinstance(exc, EngineError):
                    self.store.fail(job, str(exc), retry=exc.retry, fallback=exc.fallback)
                elif isinstance(exc, OSError) and exc.errno == errno.ENOENT:
                    self.store.fail(job, "A required file or program is missing. Run likho doctor.",
                                    retry=False, fallback=False)
                else:
                    LOG.error("Job %s failed: %s", job["id"], type(exc).__name__)
                    self.store.fail(job, f"The worker could not finish ({type(exc).__name__}).")
            except LeaseLost:
                pass

    def tick(self, *, gpu: bool | None = None) -> bool:
        if gpu is not True:
            self.local.unload_if_idle()
            if self.detecting.acquire(blocking=False):
                try:
                    self.detector.unload_if_idle()
                finally:
                    self.detecting.release()
        if gpu is not False and (jobs := self.store.claim(gpu=True)):
            from .kaggle import KaggleBatch

            with self._heartbeat(jobs, "kaggle"):
                fake = [run for run in jobs if run["route_engine"] == "fake"]
                for run in fake:
                    with self._handle_failure(run, gpu=True):
                        self._run(run, gpu=True)
                real = [run for run in jobs if run["route_engine"] != "fake"]
                if real:
                    KaggleBatch(self, self.kaggle_runner).process(real)
            return True
        if gpu is not True and (jobs := self.store.claim()):
            job = jobs[0]
            with self._heartbeat(jobs, "local"), self._handle_failure(job):
                self._run(job)
            return True
        return False

    def decode_job(self, job: dict, destination: Path) -> Audio:
        if self.stopping.is_set():
            raise Interrupted
        return decode(self.store.original(job["note_id"]), destination, self.config.max_seconds)

    def _run(self, job: dict, *, gpu: bool = False) -> None:
        with tempfile.TemporaryDirectory(dir=self.store.scratch, prefix="cpu-") as directory:
            audio = self.decode_job(job, Path(directory) / "audio.wav")
            engine = job["route_engine"]
            if engine not in self.config.engines:
                if engine == "kaggle":
                    raise EngineError("No private Kaggle notebook is configured or its daily budget is zero.",
                                      retry=False)
                raise EngineError("The requested engine is disabled.", retry=False)

            model = None
            if engine == "local":
                if job["language"] == "auto":
                    job["language"] = self.language(audio, job)
                quality = "better" if job["route_quality"] == "best" else job["route_quality"]
                select = self.config.fallback_model if job["route_variant"] else self.config.model
                model = select(quality, job["language"])
                if not model:
                    raise EngineError("The Local model is not configured.", retry=False)
                identity = (model.id, model.revision)
            elif engine == "fake":
                identity = (self.fake.id, self.fake.revision)
            else:
                identity = self.http.identity(job)

            words = bool(model and model.runtime == "faster-whisper")
            windows = audio.windows(overlap=words, seconds=24 if words or not model else 12)

            results = self.prepare(job, audio, windows, *identity)
            for index, window in enumerate(windows):
                if self.stopping.is_set():
                    raise Interrupted
                if index in results:
                    continue
                if not gpu and self.store.local_pause_needed(job):
                    self.store.yield_claim(job)
                    return
                result = Result() if audio.quiet(window) else self._transcribe(audio.read(window), job, model)
                self.checkpoint(job, windows, results, index, result)
            self.complete(job, results)

    def language(self, audio: Audio, job: dict) -> str:
        model = self.config.detector()
        windows = audio.windows(overlap=False)
        heard = [window for window in windows if not audio.quiet(window)][:LANGUAGE_WINDOWS]
        if not model or not heard:
            return "auto"
        try:
            with self.detecting:
                votes = [self.detector.transcribe(audio.read(window), job | {"translate": False}, model).language
                         for window in heard]
        except EngineError as exc:
            LOG.warning("Could not detect the language of job %s: %s", job["id"], exc)
            return "auto"
        # A tie goes to Hindi, whose model also copes with English words.
        hindi, english = votes.count("hi"), votes.count("en")
        return "en" if english > hindi else "hi" if hindi else "auto"

    def prepare(self, job: dict, audio: Audio, windows: list[Window],
                model_id: str, revision: str, *, gpu: bool = False) -> dict[int, Result]:
        status = "waiting_for_gpu" if gpu else "transcribing"
        saved = self.store.prepare(
            job, audio.duration, [asdict(window) for window in windows], model_id, revision, status
        )
        return {row["index"]: Result.unpack(row) for row in saved}

    def checkpoint(self, job: dict, windows: list[Window], results: dict[int, Result],
                   index: int, result: Result, *, gpu: bool = False) -> None:
        if reason := invalid_output(result):
            raise EngineError(reason, retry=False)
        while True:
            script = self.store.script(job)
            summary = summarize(windows, results | {index: result}, script, job["translate"])
            if gpu:
                summary["status"] = "transcribing"
            if self.store.save_chunk(job, index, result.pack(), script, **summary):
                break
        results[index] = result

    def complete(self, job: dict, results: dict[int, Result]) -> None:
        if not any(result.words or result.segments for result in results.values()):
            raise EngineError("No speech was found in the audio.", retry=False, fallback=False)
        self.store.finish(job)

    def _transcribe(self, samples: bytes, job: dict, model: Model | None) -> Result:
        if model:
            return self.local.transcribe(samples, job, model)
        if job["route_engine"] == "fake":
            return self.fake.transcribe(samples, job)
        return self.http.transcribe(samples, job)


def run_lane(worker: Worker, gpu: bool) -> None:
    lane = "kaggle" if gpu else "local"
    last_seen = -10.0
    failures = 0
    cleanup_at, cleanup_wait = 0.0, CLEANUP_SECONDS
    while not worker.stopping.is_set():
        try:
            if gpu and time.monotonic() >= cleanup_at:
                from .kaggle import ComputeRunner

                cleanup_at = time.monotonic() + cleanup_wait
                runner = ComputeRunner(worker.config)
                runner.clear_workspaces(worker.store.scratch)
                if worker.config.kaggle_notebook:
                    # An open session uses GPU hours, so this never gives up.
                    with worker._heartbeat([], lane):
                        clean = runner.recover()
                    cleanup_wait = CLEANUP_SECONDS if clean else min(cleanup_wait * 2, 1800)
                    cleanup_at = time.monotonic() + cleanup_wait
            if time.monotonic() - last_seen >= 10:
                worker.store.mark_lane(lane)
                last_seen = time.monotonic()
            worked = worker.tick(gpu=gpu)
            failures = 0
            if not worked:
                worker.stopping.wait(worker.config.poll_seconds)
        except Exception as exc:
            failures = min(failures + 1, 6)
            LOG.error("The %s lane will retry after %s.", lane, type(exc).__name__)
            worker.stopping.wait(0.25 * 2 ** (failures - 1))


def serve_worker(config: Config) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = Store(config)
    stopping = Event()

    def stop(signum, frame):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with (store.root / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.error("A Likho worker is already running for this data directory.")
            return 1
        for old in store.scratch.glob("cpu-*"):
            if old.is_dir():
                shutil.rmtree(old)
        store.remove_files()
        worker = Worker(store, stopping)
        remote = Thread(target=run_lane, args=(worker, True), name="likho-kaggle")
        notifications = Thread(target=Push(store).loop, args=(stopping,), name="likho-push")
        remote.start()
        notifications.start()
        LOG.info("Local and Kaggle lanes are ready.")
        try:
            run_lane(worker, False)
        finally:
            stopping.set()
            remote.join()
            notifications.join()
            worker.close()
        return 0
