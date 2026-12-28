from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from .config import Choices, ChoicesPatch, Config, Defaults, RunRequest, fsync_directory

ACTIVE = ("queued", "preparing", "transcribing", "waiting_for_gpu")
TERMINAL = ("done", "failed")


class UploadError(Exception):
    pass


class LeaseLost(Exception):
    pass


def timestamp(value: float | None) -> str | None:
    return datetime.fromtimestamp(value, UTC).isoformat().replace("+00:00", "Z") if value else None


def validate_choices(config: Config, defaults: Defaults, request: RunRequest) -> Choices:
    requested = request.model_dump(exclude_none=True)
    default_engine = ("fake" if config.fake else
                      "kaggle" if requested.get("quality", defaults.quality) == "best" else "local")
    engine = requested.pop("engine", default_engine)
    if engine not in config.engines and engine != default_engine:
        raise ValueError("That transcription engine is disabled.")
    return Choices(**(defaults.model_dump() | requested), engine=engine)


class Store:
    def __init__(self, config: Config):
        self.config = config
        self.root = config.directory
        self.originals = self.root / "originals"
        self.scratch = self.root / "scratch"
        self.database = self.root / "likho.sqlite3"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.originals.mkdir(mode=0o700, exist_ok=True)
        self.scratch.mkdir(mode=0o700, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(Path(__file__).with_name("schema.sql").read_text())

    @contextmanager
    def connection(self, *, write: bool = False, snapshot: bool = False):
        db = sqlite3.connect(self.database, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            if write or snapshot:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            if db.in_transaction:
                db.commit()
        finally:
            db.close()

    def defaults(self) -> Defaults:
        with self.connection() as db:
            row = db.execute("SELECT defaults FROM settings WHERE id=1").fetchone()
        return Defaults.model_validate_json(row["defaults"]) if row else Defaults()

    def update_defaults(self, patch: ChoicesPatch) -> Defaults:
        with self.connection(write=True) as db:
            row = db.execute("SELECT defaults FROM settings WHERE id=1").fetchone()
            defaults = Defaults.model_validate_json(row["defaults"]) if row else Defaults()
            defaults = defaults.model_copy(update=patch.model_dump(exclude_none=True))
            db.execute(
                "INSERT INTO settings VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET defaults=excluded.defaults",
                (defaults.model_dump_json(),),
            )
        return defaults

    def original(self, note_id: str) -> Path:
        return self.originals / note_id

    @staticmethod
    def changed(db: sqlite3.Connection, note_id: str, kind: str = "updated") -> None:
        event = db.execute("INSERT INTO changes(note_id, kind) VALUES (?, ?)", (note_id, kind))
        db.execute("UPDATE notes SET updated_at=? WHERE id=?", (time.time(), note_id))
        if event.lastrowid % 256 == 0:
            db.execute("DELETE FROM changes WHERE id <= ?", (event.lastrowid - 16384,))

    @staticmethod
    def _new_run(db: sqlite3.Connection, note_id: str, choices: Choices, now: float) -> str:
        def add(run_id: str, engine: str, quality: str, preview_for: str | None) -> None:
            db.execute(
                """INSERT INTO runs(id, note_id, preview_for, status, engine, route_engine, route_quality,
                                    language, script, quality, translate, created_at, ready_at)
                   VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, note_id, preview_for, engine, engine, quality, choices.language, choices.script,
                 quality, choices.translate, now, now),
            )

        run_id = uuid4().hex
        add(run_id, choices.engine, choices.quality, None)
        if choices.quality == "best" and choices.preview:
            add(uuid4().hex, "fake" if choices.engine == "fake" else "local", "quick", run_id)
        return run_id

    def save(self, stream: BinaryIO, filename: str, content_type: str, choices: Choices) -> tuple[str, bool, str]:
        note_id = uuid4().hex
        digest = hashlib.sha256()
        size = 0
        tmp = None
        # Use a separate path per upload. The transaction serializes duplicate recognition and publication.
        try:
            with tempfile.NamedTemporaryFile(dir=self.originals, prefix=".incoming-", delete=False) as pending:
                tmp = Path(pending.name)
                while block := stream.read(1024 * 1024):
                    size += len(block)
                    if size > self.config.max_bytes:
                        raise UploadError(f"The file exceeds the {self.config.max_bytes:,}-byte upload limit.")
                    pending.write(block)
                    digest.update(block)
                if not size:
                    raise UploadError("The file is empty.")
                pending.flush()
                os.fsync(pending.fileno())
            now = time.time()
            name = filename.replace("\\", "/").rsplit("/", 1)[-1][:255] or "voice-note"
            mime = content_type.split(";", 1)[0].strip().lower()
            if not (mime.startswith(("audio/", "video/")) and mime.isascii() and mime.isprintable()):
                mime = "application/octet-stream"
            with self.connection(write=True) as db:
                if previous := db.execute("SELECT id FROM notes WHERE sha256=?", (digest.hexdigest(),)).fetchone():
                    run = db.execute(
                        "SELECT id FROM runs WHERE note_id=? AND preview_for IS NULL ORDER BY rowid DESC LIMIT 1",
                        (previous["id"],),
                    ).fetchone()
                    return previous["id"], True, run["id"]
                # A power loss before the DB commit can leave an unreferenced file, never a phantom receipt.
                os.replace(tmp, self.original(note_id))
                fsync_directory(self.originals)
                db.execute(
                    """INSERT INTO notes(id,sha256,filename,content_type,size_bytes,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (note_id, digest.hexdigest(), name, mime, size, now, now),
                )
                run_id = self._new_run(db, note_id, choices, now)
                self.changed(db, note_id)
            return note_id, False, run_id
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise UploadError("Likho has no space to save this file.") from exc
            raise
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    def rerun(self, note_id: str, choices: Choices) -> str | None:
        with self.connection(write=True) as db:
            if not db.execute("SELECT 1 FROM notes WHERE id=?", (note_id,)).fetchone():
                return None
            existing = db.execute(
                """SELECT id FROM runs WHERE note_id=? AND preview_for IS NULL
                   AND engine=? AND language=? AND script=? AND quality=? AND translate=?
                   AND status NOT IN ('done','failed') ORDER BY rowid DESC LIMIT 1""",
                (note_id, choices.engine, choices.language, choices.script, choices.quality, choices.translate),
            ).fetchone()
            if existing:
                return existing["id"]
            run_id = self._new_run(db, note_id, choices, time.time())
            self.changed(db, note_id)
            return run_id

    def edit(self, note_id: str, run_id: str, text: str | None) -> bool:
        with self.connection(write=True) as db:
            edited = db.execute(
                "UPDATE runs SET edited_text=? WHERE id=? AND note_id=?", (text, run_id, note_id)
            ).rowcount
            if edited:
                self.changed(db, note_id)
        return bool(edited)

    def delete(self, note_id: str) -> bool:
        with self.connection(write=True) as db:
            deleted = db.execute("DELETE FROM notes WHERE id=?", (note_id,)).rowcount
            if deleted:
                self.changed(db, note_id, "deleted")
        if deleted:
            self.original(note_id).unlink(missing_ok=True)
            fsync_directory(self.originals)
        return bool(deleted)

    @staticmethod
    def _note(db: sqlite3.Connection, row: sqlite3.Row) -> dict:
        note = dict(row)
        runs = db.execute(
            """SELECT r.*, COALESCE(parent.rowid, r.rowid) AS run_order
               FROM runs AS r LEFT JOIN runs AS parent ON parent.id=r.preview_for
               WHERE r.note_id=? ORDER BY run_order DESC, r.preview_for IS NOT NULL""",
            (row["id"],),
        ).fetchall()
        primary = runs[0]
        shown = next((run for run in runs if run["status"] == "done"), None)
        note.update(
            status=primary["status"],
            shown_transcript_id=shown["id"] if shown else None,
            transcripts=[Store._transcript(run) for run in runs],
            created_at=timestamp(row["created_at"]),
            updated_at=timestamp(row["updated_at"]),
        )
        return note

    @staticmethod
    def _transcript(row: sqlite3.Row) -> dict:
        keys = (
            "id status engine actual_engine language detected_language quality model_id model_revision text "
            "edited_text translation error fallback_reason attempts chunks_done chunks_total elapsed_seconds"
        )
        result = {key: row[key] for key in keys.split()}
        result.update(
            script=row["output_script"] or row["script"],
            translate=bool(row["translate"]),
            segments=json.loads(row["segments"]),
            created_at=timestamp(row["created_at"]),
            started_at=timestamp(row["started_at"]),
            finished_at=timestamp(row["finished_at"]),
        )
        return result

    def note(self, note_id: str) -> dict | None:
        with self.connection(snapshot=True) as db:
            row = db.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
            return self._note(db, row) if row else None

    def list_notes(self, query: str, limit: int, offset: int) -> list[dict]:
        with self.connection(snapshot=True) as db:
            rows = db.execute(
                """SELECT notes.* FROM notes
                   WHERE instr(lower(filename), lower(?)) OR EXISTS (
                      SELECT 1 FROM runs WHERE note_id=notes.id
                      AND (instr(lower(text), lower(?)) OR instr(lower(edited_text), lower(?))
                           OR instr(lower(translation), lower(?)))
                   )
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                (query, query, query, query, limit, offset),
            ).fetchall()
            return [self._note(db, row) for row in rows]

    def run(self, run_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            return self._transcript(row) if row else None

    def events(self, after: int | None = None) -> tuple[int, list[dict]]:
        with self.connection(snapshot=True) as db:
            last = db.execute("SELECT COALESCE(MAX(id), 0) FROM changes").fetchone()[0]
            rows = db.execute("SELECT * FROM changes WHERE id>? ORDER BY id LIMIT 100", (after,)).fetchall()
            return last, [dict(row) for row in rows]

    def _update_claim(self, db: sqlite3.Connection, job: dict, values: dict) -> None:
        updates = ", ".join(f"{name}=?" for name in values)
        updated = db.execute(
            f"UPDATE runs SET {updates} WHERE id=? AND lease_token=? AND lease_until>?",
            (*values.values(), job["id"], job["lease_token"], time.time()),
        ).rowcount
        if not updated:
            raise LeaseLost
        self.changed(db, job["note_id"])

    def progress(self, job: dict, **values) -> None:
        with self.connection(write=True) as db:
            self._update_claim(db, job, values)

    def heartbeat(self, jobs: list[dict]) -> None:
        with self.connection(write=True) as db:
            now = time.time()
            for job in jobs:
                db.execute(
                    "UPDATE runs SET lease_until=? WHERE id=? AND lease_token=? AND lease_until>?",
                    (now + self.config.lease_seconds, job["id"], job["lease_token"], now),
                )

    def _failure(self, job: dict, message: str, *, retry: bool, fallback: bool) -> dict:
        values = {"error": message, "lease_token": None, "lease_until": None}
        now = time.time()
        if retry and job["route_attempts"] < self.config.max_attempts:
            status = "waiting_for_gpu" if job["route_engine"] == "kaggle" and job["chunk_plan"] else "queued"
            backoff = self.config.retry_seconds * 2 ** (job["route_attempts"] - 1)
            return values | {"status": status, "ready_at": now + backoff}
        if fallback and not job["fallback_reason"]:
            if job["route_engine"] != "local":
                return values | self._fallback_values(job, message, "better", now)
            if job["route_quality"] != "quick":
                return values | self._fallback_values(job, message, "quick", now)
        return values | {
            "status": "failed", "finished_at": now, "elapsed_seconds": now - job["started_at"],
        }

    @staticmethod
    def _fallback_values(job: dict, message: str, quality: str, now: float) -> dict:
        return {
            "status": "queued", "route_engine": "local", "route_quality": quality,
            "fallback_reason": f"{job['route_engine']} could not finish. Using Local {quality.title()}. {message}",
            "ready_at": now, "route_attempts": 0,
        }

    def fail(self, job: dict, message: str, *, retry: bool = True, fallback: bool = True) -> None:
        with self.connection(write=True) as db:
            self._update_claim(db, job, self._failure(job, message, retry=retry, fallback=fallback))

    def claim(self, *, gpu: bool = False) -> list[dict]:
        with self.connection(write=True) as db:
            now = time.time()
            expired = db.execute("SELECT * FROM runs WHERE lease_until<=?", (now,)).fetchall()
            for row in expired:
                job = dict(row)
                values = self._failure(job, "The worker stopped. Resuming saved work.", retry=True, fallback=True)
                updates = ", ".join(f"{name}=?" for name in values)
                db.execute(f"UPDATE runs SET {updates} WHERE id=?", (*values.values(), job["id"]))
                self.changed(db, job["note_id"])
            if gpu:
                rows = db.execute(
                    """SELECT * FROM runs WHERE status='waiting_for_gpu' AND ready_at<=? AND lease_token IS NULL
                       ORDER BY ready_at, rowid LIMIT ?""",
                    (now, self.config.kaggle_batch_size),
                ).fetchall()
                if len(rows) < self.config.kaggle_batch_size and (
                    not rows or now - rows[0]["ready_at"] < self.config.kaggle_batch_seconds
                ):
                    return []
            else:
                rows = db.execute(
                    """SELECT * FROM runs WHERE status='queued' AND ready_at<=?
                       ORDER BY (route_engine='kaggle'), (preview_for IS NULL), ready_at, rowid LIMIT 1""",
                    (now,),
                ).fetchall()
            jobs = []
            for row in rows:
                job = dict(row)
                job.update(
                    status="waiting_for_gpu" if gpu else "preparing",
                    attempts=job["attempts"] + 1,
                    route_attempts=job["route_attempts"] + 1,
                    started_at=job["started_at"] or now,
                    lease_token=uuid4().hex,
                    lease_until=now + self.config.lease_seconds,
                )
                fields = "status attempts route_attempts started_at lease_token lease_until".split()
                db.execute(
                    """UPDATE runs SET status=?,attempts=?,route_attempts=?,started_at=?,lease_token=?,lease_until=?
                       WHERE id=?""",
                    (*(job[key] for key in fields), job["id"]),
                )
                self.changed(db, job["note_id"])
                jobs.append(job)
            return jobs

    def prepare(self, job: dict, duration: float, plan: list, model_id: str, revision: str,
                status: str = "transcribing") -> list[dict]:
        with self.connection(write=True) as db:
            plan_json = json.dumps(plan)
            if (job["actual_engine"], job["model_id"], job["model_revision"], job["chunk_plan"]) != (
                job["route_engine"], model_id, revision, plan_json
            ):
                db.execute("DELETE FROM chunks WHERE run_id=?", (job["id"],))
                self._update_claim(db, job, {
                    "chunks_done": 0, "text": "", "translation": None, "detected_language": None,
                    "segments": "[]", "output_script": None,
                })
            self._update_claim(db, job, {
                "status": status, "actual_engine": job["route_engine"], "model_id": model_id,
                "model_revision": revision, "chunk_plan": plan_json, "chunks_total": len(plan), "error": None,
            })
            db.execute("UPDATE notes SET duration_seconds=? WHERE id=?", (duration, job["note_id"]))
            rows = db.execute(
                "SELECT chunk_index, result FROM chunks WHERE run_id=? ORDER BY chunk_index", (job["id"],)
            ).fetchall()
            job["chunk_plan"] = plan_json
            return [{"index": row["chunk_index"], **json.loads(row["result"])} for row in rows]

    def wait_for_gpu(self, job: dict, duration: float, plan: list) -> None:
        with self.connection(write=True) as db:
            self._update_claim(db, job, {
                "status": "waiting_for_gpu", "chunks_total": len(plan), "chunk_plan": json.dumps(plan),
                "attempts": job["attempts"] - 1, "route_attempts": job["route_attempts"] - 1,
                "lease_token": None, "lease_until": None, "ready_at": time.time(), "error": None,
            })
            db.execute("UPDATE notes SET duration_seconds=? WHERE id=?", (duration, job["note_id"]))

    def save_chunk(self, job: dict, index: int, payload: dict, **summary) -> None:
        with self.connection(write=True) as db:
            self._update_claim(db, job, summary)
            db.execute(
                """INSERT INTO chunks(run_id,chunk_index,result) VALUES(?,?,?)
                   ON CONFLICT(run_id,chunk_index) DO UPDATE SET result=excluded.result""",
                (job["id"], index, json.dumps(payload, ensure_ascii=False)),
            )

    def yield_claim(self, job: dict, *, gpu: bool = False) -> None:
        self.progress(
            job, status="waiting_for_gpu" if gpu else "queued", lease_token=None, lease_until=None,
            attempts=job["attempts"] - 1, route_attempts=job["route_attempts"] - 1, ready_at=time.time(),
        )

    def finish(self, job: dict) -> None:
        now = time.time()
        self.progress(
            job, status="done", error=None, finished_at=now, elapsed_seconds=now - job["started_at"],
            lease_token=None, lease_until=None,
        )
