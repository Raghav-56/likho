from __future__ import annotations

import fcntl
import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from uuid import uuid4

from .audio import Audio, Window
from .config import Config, Model
from .engines import Interrupted, wav_bytes
from .recognition import EngineError, Result, whisper_language
from .store import LeaseLost

LOG = logging.getLogger(__name__)
MAX_TASKS = 96
ARCHIVE_BYTES = 8 * 1024 * 1024
CLEANUP_SECONDS = 165
TRANSFER_SECONDS = 150


@dataclass
class Prepared:
    job: dict
    audio: Audio
    windows: list[Window]
    model: Model
    results: dict[int, Result]


class KaggleBatch:
    def __init__(self, worker, runner=None):
        self.worker = worker
        self.store = worker.store
        self.config = worker.config
        self.runner = runner or ComputeRunner(self.config)

    def _reserve(self, batch_id: str) -> None:
        reserve = self.config.kaggle_start_timeout + self.config.kaggle_run_timeout + TRANSFER_SECONDS + CLEANUP_SECONDS
        with self.store.connection(write=True) as db:
            now = time.time()
            db.execute("DELETE FROM kaggle_usage WHERE started_at<?", (now - 48 * 3600,))
            (used,) = db.execute(
                "SELECT COALESCE(SUM(seconds),0) FROM kaggle_usage WHERE started_at>?", (now - 86400,)
            ).fetchone()
            if used + reserve > self.config.kaggle_daily_hours * 3600:
                raise EngineError("The daily Kaggle limit has been reached.", retry=False)
            db.execute("INSERT INTO kaggle_usage VALUES (?,?,?)", (batch_id, now, reserve))

    def process(self, jobs: list[dict]) -> None:
        if not self.config.kaggle_notebook or not self.config.kaggle_daily_hours:
            for job in jobs:
                with self.worker._handle_failure(job, gpu=True):
                    raise EngineError("Kaggle is disabled.", retry=False)
            return

        with tempfile.TemporaryDirectory(dir=self.store.scratch, prefix="gpu-") as workspace:
            work = Path(workspace)
            prepared = {}
            for job in jobs:
                with self.worker._handle_failure(job, gpu=True):
                    model = self.config.model("best", job["language"])
                    if job["translate"] and not model.translation:
                        model = self.config.fallback_model("best", job["language"])
                        if not model or not model.translation:
                            raise EngineError("The Kaggle model cannot translate this language.", retry=False)
                    audio = self.worker.decode_job(job, work / f"{job['id']}.wav")
                    if job["language"] == "auto":
                        job["language"] = self.worker.language(audio, job)
                    words = model.runtime == "faster-whisper"
                    windows = audio.windows(overlap=words, seconds=24 if words else 12)
                    results = self.worker.prepare(job, audio, windows, model.id, model.revision, gpu=True)
                    for index, window in enumerate(windows):
                        if index not in results and audio.quiet(window):
                            self.worker.checkpoint(job, windows, results, index, Result())
                    if len(results) == len(windows):
                        self.worker.complete(job, results)
                    else:
                        prepared[job["id"]] = Prepared(job, audio, windows, model, results)
            if prepared:
                self._submit(work, prepared)

    def _stage(self, work: Path, prepared: dict[str, Prepared]) -> tuple[list[dict], dict]:
        pending = deque(
            (item, iter([i for i in range(len(item.windows)) if i not in item.results]))
            for item in prepared.values()
        )
        tasks, index_map = [], {}
        block = 0
        archive = None
        file_bytes = 0
        try:
            while pending and len(tasks) < MAX_TASKS:
                item, indices = pending.popleft()
                index = next(indices, None)
                if index is None:
                    continue
                pending.append((item, indices))
                task_id = f"{item.job['id']}.{index}"
                audio = wav_bytes(item.audio.read(item.windows[index]))
                if not archive or file_bytes + len(audio) > ARCHIVE_BYTES:
                    if archive:
                        archive.close()
                    block += 1
                    name = f"likho-audio-{block:02}.zip"
                    archive = zipfile.ZipFile(work / name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2)
                    file_bytes = 0
                archive.writestr(task_id + ".wav", audio)
                file_bytes += len(audio)
                index_map[task_id] = (item, index)
                tasks.append({
                    "id": task_id, "archive": name, "file": task_id + ".wav",
                    "model_id": item.model.id, "revision": item.model.revision, "runtime": item.model.runtime,
                    "compute_type": item.model.compute_type, "beam_size": item.model.beam_size,
                    "language": whisper_language(item.model.inference_language or item.job["language"]),
                    "translate": bool(item.job["translate"]), "initial_prompt": item.model.initial_prompt,
                })
        finally:
            if archive:
                archive.close()
        return tasks, index_map

    def _submit(self, work: Path, prepared: dict[str, Prepared]) -> None:
        batch_id = "likho-" + uuid4().hex[:16]
        finished, remote_errors = set(), set()
        rejected = {}
        index_map = {}

        def update(payload: dict) -> None:
            if payload.get("batch_id") != batch_id:
                return
            remote_errors.update(set(payload.get("errors", {})) & index_map.keys())
            for key, raw in payload.get("results", {}).items():
                if key not in index_map or key in finished:
                    continue
                item, index = index_map[key]
                try:
                    result = Result.unpack(raw)
                except (ValueError, TypeError, KeyError, AttributeError):
                    remote_errors.add(key)
                    continue
                try:
                    self.worker.checkpoint(item.job, item.windows, item.results, index, result, gpu=True)
                except LeaseLost:
                    prepared.pop(item.job["id"], None)
                except EngineError as exc:
                    rejected[item.job["id"]] = exc
                else:
                    finished.add(key)

        failure = None
        try:
            tasks, index_map = self._stage(work, prepared)
            _write_json(work / "likho-manifest.json", {"batch_id": batch_id, "tasks": tasks})
            self._reserve(batch_id)
            result = self.runner.run(work, batch_id, update, self.worker.stopping)
            if result is not None:
                with self.store.connection(write=True) as db:
                    db.execute("UPDATE kaggle_usage SET seconds=? WHERE id=?", (result, batch_id))
        except (EngineError, Interrupted) as exc:
            failure = exc
        except Exception as exc:
            LOG.warning("Could not process Kaggle batch (%s).", type(exc).__name__)
            failure = EngineError("Could not prepare or read the Kaggle batch.")

        failures = {index_map[key][0].job["id"] for key in (index_map.keys() - finished) | remote_errors}
        for item in prepared.values():
            with self.worker._handle_failure(item.job, gpu=True):
                if item.job["id"] in rejected:
                    raise rejected[item.job["id"]]
                if len(item.results) == len(item.windows):
                    self.worker.complete(item.job, item.results)
                elif failure is not None:
                    raise failure
                elif item.job["id"] in failures:
                    raise EngineError("Kaggle did not return every chunk. Saved chunks will be reused.")
                else:
                    self.store.yield_claim(item.job, gpu=True)


def _write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False))
    temporary.replace(path)


class ComputeRunner:
    def __init__(self, config: Config):
        self.config = config
        self.state = config.directory / "kaggle"
        self.state.mkdir(mode=0o700, exist_ok=True)

    def run(self, work: Path, batch_id: str, update, stopping: Event) -> float | None:
        if not (self.config.kaggle_project / ".venv/bin/kaggle-compute").is_file():
            raise EngineError("The kaggle-compute runner is missing. Check LIKHO_KAGGLE_PROJECT.", retry=False)
        self._spec(work, batch_id)
        process = self._launch(work)
        last_stamp = None

        def checkpoint():
            nonlocal last_stamp
            path = work / "checkpoint.json"
            try:
                stamp = path.stat().st_mtime_ns
                if stamp != last_stamp:
                    update(json.loads(path.read_text()))
                    last_stamp = stamp
            except (FileNotFoundError, json.JSONDecodeError):
                pass

        try:
            while process.poll() is None:
                if stopping.wait(0.5):
                    raise Interrupted
                checkpoint()
            checkpoint()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=CLEANUP_SECONDS + 10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        outcome_path = work / "runner-result.json"
        outcome = json.loads(outcome_path.read_text()) if outcome_path.exists() else {}
        cancellation = outcome.get("cancellation")
        if cancellation:
            LOG.info("Kaggle batch %s cancellation: %s", batch_id, cancellation)
        if message := outcome.get("error"):
            raise EngineError(message, retry=outcome.get("retry", True))
        if process.returncode:
            raise EngineError("The Kaggle runner stopped before finishing the batch.")
        return outcome.get("seconds")

    def _spec(self, work: Path, batch_id: str | None) -> None:
        _write_json(work / "runner-spec.json", {
            "state": str(self.state), "project": str(self.config.kaggle_project.resolve()),
            "batch_id": batch_id, "notebook": self.config.kaggle_notebook,
            "start_timeout": self.config.kaggle_start_timeout, "run_timeout": self.config.kaggle_run_timeout,
        })

    @staticmethod
    def _launch(work: Path):
        # Detached supervisor outlives a queue-worker SIGKILL and still requests cancellation.
        return subprocess.Popen([sys.executable, "-m", "likho.kaggle", str(work)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)

    def recover(self) -> None:
        if not list((self.state / "kaggle-compute/sessions").glob("*.json")):
            return
        with tempfile.TemporaryDirectory(dir=self.state, prefix="cleanup-") as directory:
            work = Path(directory)
            self._spec(work, None)
            process = self._launch(work)
            try:
                process.wait(timeout=CLEANUP_SECONDS + 10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
            outcome = work / "runner-result.json"
            if outcome.is_file() and json.loads(outcome.read_text()).get("error"):
                LOG.warning("Likho could not confirm recovery of its recorded Kaggle sessions.")


def _bounded(command: list[str], work: Path, env: dict, timeout: int, stopping: Event) -> int:
    child = subprocess.Popen(command, cwd=work, env=env, stdout=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    until = time.monotonic() + timeout
    while child.poll() is None and not stopping.wait(0.2) and time.monotonic() < until:
        pass
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            return child.wait(timeout=CLEANUP_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    return child.wait()


def _settlement(log_path: Path, batch_id: str) -> dict:
    if log_path.is_file():
        for line in reversed(log_path.read_text().splitlines()):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("job") == batch_id:
                cancellation = record.get("cancellation", "unknown")
                outcome = {"cancellation": cancellation}
                if cancellation in ("confirmed", "accepted") and isinstance(record.get("gpu_hours"), (int, float)):
                    # Round up the runner's estimate and keep a minute of headroom.
                    outcome["seconds"] = max(0, record["gpu_hours"] * 3600) + 60
                return outcome
    return {}


def _supervise(work: Path) -> int:
    spec = json.loads((work / "runner-spec.json").read_text())
    root = Path(spec["state"])
    project = Path(spec["project"])
    environment = os.environ | {"XDG_STATE_HOME": str(root)}
    runner = str(project / ".venv/bin/kaggle-compute")
    kaggle = str(project / ".venv/bin/kaggle")
    session_files = root / "kaggle-compute/sessions"
    stopping = Event()

    def stop(signum, frame):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def clean_sessions() -> bool:
        for session_file in sorted(session_files.glob("*.json")):
            if session_file.stem.isdecimal():
                _bounded([runner, "--cancel-session", session_file.stem], work, environment, 45, Event())
        return not any(session_files.glob("*.json"))

    def report(**result) -> int:
        _write_json(work / "runner-result.json", result)
        return int("error" in result)

    try:
        with (root / "runner.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return report(error="A previous Likho Kaggle batch is still cleaning up.")
            if not clean_sessions():
                return report(error="Kaggle did not cancel an earlier session. Likho has paused GPU work.")
            if not spec["batch_id"]:
                return report()

            # Pull only into the private work directory. Verify the server's privacy flag before upload.
            metadata = work / "metadata"
            code = _bounded([kaggle, "kernels", "pull", spec["notebook"], "-m", "-p", str(metadata)],
                            work, environment, 45, stopping)
            metadata_path = metadata / "kernel-metadata.json"
            if code or not metadata_path.is_file():
                return report(error="Could not verify the Kaggle notebook is private.")
            notebook = json.loads(metadata_path.read_text())
            if notebook.get("is_private") is not True or notebook.get("id", "").lower() != spec["notebook"].lower():
                return report(error="Choose a private Kaggle notebook before sending audio.", retry=False)

            package = Path(__file__).parent
            script = package / "kaggle_gpu_task.py"
            command = [
                runner, "--notebook", spec["notebook"], "--label", spec["batch_id"], "--internet",
                "--start-timeout", str(spec["start_timeout"]), "--run-timeout", str(spec["run_timeout"]),
                "--checkpoint", "likho-results.json", str(work / "checkpoint.json"), "--checkpoint-interval", "8",
                "--upload", str(script), "likho_gpu_task.py",
                "--upload", str(package / "recognition.py"), "likho_recognition.py",
                "--upload", str(work / "likho-manifest.json"), "likho-manifest.json",
            ]
            for archive in sorted(work.glob("likho-audio-*.zip")):
                command.extend(("--upload", str(archive), archive.name))
            command.append(str(script))
            try:
                timeout = spec["start_timeout"] + spec["run_timeout"] + TRANSFER_SECONDS
                code = _bounded(command, work, environment, timeout, stopping)
            finally:
                clean = clean_sessions()
            outcome = _settlement(root / "kaggle-compute/runs.jsonl", spec["batch_id"])
            if not clean:
                return report(**outcome, error="Kaggle session cleanup is pending.")
            if code:
                return report(**outcome, error="Kaggle could not finish the batch.")
            return report(**outcome)
    except (OSError, ValueError, KeyError, TypeError):
        return report(error="The Kaggle runner could not complete its session checks.")


if __name__ == "__main__":
    raise SystemExit(_supervise(Path(sys.argv[1])))
