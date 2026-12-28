from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from uuid import uuid4

from .audio import Audio, Window
from .config import Config, Model
from .engines import Interrupted, wav_bytes
from .queueing import GPU_SESSION_CHUNKS
from .recognition import EngineError, Result, whisper_language
from .store import LeaseLost

LOG = logging.getLogger(__name__)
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
        # The Run that is due first gets all the room it needs, as everywhere else in the queue.
        waiting = [(item, index) for item in sorted(prepared.values(), key=lambda item: item.job["due_at"])
                   for index in range(len(item.windows)) if index not in item.results][:GPU_SESSION_CHUNKS]
        tasks, index_map = [], {}
        block = 0
        archive = current = None
        file_bytes = 0
        try:
            for item, index in waiting:
                task_id = f"{item.job['id']}.{index}"
                audio = wav_bytes(item.audio.read(item.windows[index]))
                # An archive holds one Run, so that Run's audio can be withdrawn before the upload.
                if not archive or item is not current or file_bytes + len(audio) > ARCHIVE_BYTES:
                    current = item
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

        def wanted() -> bool:
            """Withdraw the audio of Runs that were cancelled or deleted. False when none are left."""
            for run_id in prepared.keys() - self.store.held([item.job for item in prepared.values()]):
                del prepared[run_id]
                for name in {task["archive"] for task in tasks if task["id"].startswith(run_id + ".")}:
                    empty = work / (name + ".empty")
                    zipfile.ZipFile(empty, "w").close()
                    empty.replace(work / name)
            return bool(prepared)

        def settle(seconds: float) -> None:
            with self.store.connection(write=True) as db:
                db.execute("UPDATE kaggle_usage SET seconds=? WHERE id=?", (seconds, batch_id))

        failure = None
        tasks = []
        try:
            if not wanted():
                return
            tasks, index_map = self._stage(work, prepared)
            _write_json(work / "likho-manifest.json", {"batch_id": batch_id, "tasks": tasks})
            self._reserve(batch_id)
            self.runner.run(work, batch_id, update, self.worker.stopping, wanted=wanted, settle=settle)
        except (EngineError, Interrupted) as exc:
            failure = exc
        except Exception as exc:
            LOG.warning("Could not process Kaggle batch (%s).", type(exc).__name__)
            failure = EngineError("Could not prepare or read the Kaggle batch.")

        failures = {index_map[key][0].job["id"] for key in (index_map.keys() - finished) | remote_errors}
        sent = {item.job["id"] for item, _ in index_map.values()}
        for item in prepared.values():
            with self.worker._handle_failure(item.job, gpu=True):
                if sent and item.job["id"] not in sent:
                    # The session was full, so its outcome says nothing about this Run.
                    self.store.yield_claim(item.job, gpu=True)
                elif item.job["id"] in rejected:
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

    def run(self, work: Path, batch_id: str, update, stopping: Event, *, wanted, settle) -> None:
        """Run one batch. `wanted` is asked throughout, and `settle` gets the GPU seconds once they are known."""
        if not (self.config.kaggle_project / ".venv/bin/kaggle-compute").is_file():
            settle(0)
            raise EngineError("The kaggle-compute runner is missing. Check LIKHO_KAGGLE_PROJECT.", retry=False)
        if not wanted():
            settle(0)
            return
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
                if stopping.wait(0.5) or not wanted():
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
            if outcome.get("seconds") is not None:
                settle(outcome["seconds"])

        cancellation = outcome.get("cancellation")
        if cancellation:
            LOG.info("Kaggle batch %s cancellation: %s", batch_id, cancellation)
        if message := outcome.get("error"):
            raise EngineError(message, retry=outcome.get("retry", True))
        if process.returncode:
            raise EngineError("The Kaggle runner stopped before finishing the batch.")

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

    def clear_workspaces(self, scratch: Path) -> None:
        """Remove audio that a killed worker left behind, unless its supervisor is still using it."""
        with (self.state / "runner.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            for old in [*scratch.glob("gpu-*"), *self.state.glob("cleanup-*")]:
                shutil.rmtree(old, ignore_errors=True)

    def recover(self) -> bool:
        """Cancel recorded sessions that are still open. Return whether none are left."""
        if not list((self.state / "kaggle-compute/sessions").glob("*.json")):
            return True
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
            clean = outcome.is_file() and not json.loads(outcome.read_text()).get("error")
            if not clean:
                LOG.warning("A recorded Kaggle session may still be open. Likho will try to cancel it again.")
            return clean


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

    launched = False

    def report(**result) -> int:
        if not launched:
            result["seconds"] = 0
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
            launched = True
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
