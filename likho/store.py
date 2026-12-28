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

from .config import Choices, ChoicesPatch, Config, Defaults, RunRequest, Urgency, fsync_directory
from .queueing import URGENCY_SECONDS, SessionCount, batch_start, gpu_lane, remaining

ACTIVE = ("queued", "preparing", "transcribing", "waiting_for_gpu")
SUMMARY_CHARACTERS = 300
TERMINAL = ("done", "failed", "cancelled")
# What an attempt leaves for the reader. A Fallback starts over, so these are kept until it does better.
ATTEMPT = ("text", "segments", "translation", "detected_language", "output_script", "actual_engine", "model_id",
           "model_revision", "chunks_done", "chunks_total")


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
        with self.connection(write=True) as db:
            fields = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "route_variant" not in fields:
                db.execute("ALTER TABLE runs ADD COLUMN route_variant INTEGER NOT NULL DEFAULT 0")
            if "urgency" not in fields:
                db.execute("ALTER TABLE runs ADD COLUMN urgency TEXT NOT NULL DEFAULT 'hour'")
            if "due_at" not in fields:
                db.execute("ALTER TABLE runs ADD COLUMN due_at REAL NOT NULL DEFAULT 0")
                db.execute("UPDATE runs SET due_at=created_at+3600")
                db.execute("UPDATE runs SET status='waiting_for_gpu' WHERE route_engine='kaggle' AND status='queued'")
            if "earlier" not in fields:
                db.execute("ALTER TABLE runs ADD COLUMN earlier TEXT")
            if "session_hash" not in {row["name"] for row in db.execute("PRAGMA table_info(push_subscriptions)")}:
                db.execute("ALTER TABLE push_subscriptions ADD COLUMN session_hash TEXT "
                           "REFERENCES sessions(token_hash) ON DELETE CASCADE")
            db.execute("CREATE INDEX IF NOT EXISTS runs_due ON runs(status, due_at, ready_at)")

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
            status = "waiting_for_gpu" if gpu_lane(engine, quality) else "queued"
            db.execute(
                """INSERT INTO runs(id, note_id, preview_for, status, engine, route_engine, route_quality,
                                    language, script, quality, urgency, due_at, translate, created_at, ready_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, note_id, preview_for, status, engine, engine, quality, choices.language, choices.script,
                 quality, choices.urgency, now + URGENCY_SECONDS[choices.urgency], choices.translate, now, now),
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
                   AND engine=? AND language=? AND script=? AND quality=? AND translate=? AND urgency=?
                   AND status NOT IN ('done','failed','cancelled') ORDER BY rowid DESC LIMIT 1""",
                (note_id, choices.engine, choices.language, choices.script, choices.quality, choices.translate, choices.urgency),
            ).fetchone()
            if existing:
                return existing["id"]
            same = db.execute(
                """SELECT * FROM runs WHERE note_id=? AND preview_for IS NULL AND status='done'
                   AND engine=? AND language=? AND quality=? AND translate=? ORDER BY rowid DESC LIMIT 1""",
                (note_id, choices.engine, choices.language, choices.quality, choices.translate),
            ).fetchone()
            # Only the Script changed, so there is nothing to recognise again.
            run_id = self._write_family(db, same, choices.script) if same and same["script"] != choices.script else None
            run_id = run_id or self._new_run(db, note_id, choices, time.time())
            self.changed(db, note_id)
            return run_id

    @staticmethod
    def _respelled(db: sqlite3.Connection, run: sqlite3.Row, script: str) -> dict | None:
        """Write a finished Run's saved recognition in another Script."""
        from .audio import Window, summarize
        from .recognition import Result

        windows = [Window(**window) for window in json.loads(run["chunk_plan"] or "[]")]
        saved = db.execute("SELECT chunk_index, result FROM chunks WHERE run_id=?", (run["id"],)).fetchall()
        if not windows or len(saved) != len(windows):
            return None
        results = {row["chunk_index"]: Result.unpack(json.loads(row["result"])) for row in saved}
        return summarize(windows, results, script, bool(run["translate"])) | {"script": script}

    def _respell(self, db: sqlite3.Connection, run: sqlite3.Row, script: str) -> str | None:
        """Change the Script in place. A hand edit stays as it is, so then the new Script gets its own Transcript."""
        values = self._respelled(db, run, script)
        if values is None:
            return None
        if run["edited_text"] is None:
            db.execute(f"UPDATE runs SET {','.join(f'{key}=?' for key in values)} WHERE id=?",
                       (*values.values(), run["id"]))
            return run["id"]
        now = time.time()
        copy = dict(run) | values | {
            "id": uuid4().hex, "edited_text": None, "created_at": now, "started_at": now, "finished_at": now,
            "elapsed_seconds": 0, "due_at": now,
        }
        db.execute(f"INSERT INTO runs({','.join(copy)}) VALUES ({','.join('?' * len(copy))})", (*copy.values(),))
        db.execute(
            "INSERT INTO chunks(run_id,chunk_index,result) SELECT ?,chunk_index,result FROM chunks WHERE run_id=?",
            (copy["id"], run["id"]),
        )
        return copy["id"]

    def _write_family(self, db: sqlite3.Connection, chosen: sqlite3.Row, script: str) -> str | None:
        """Change a Run, and the Best Run and Preview that belong together. Return the chosen Run's Transcript."""
        if chosen["status"] in ("failed", "cancelled"):
            return None
        best = chosen["preview_for"] or chosen["id"]
        family = db.execute("SELECT * FROM runs WHERE id=? OR preview_for=? ORDER BY id=? DESC",
                            (best, best, chosen["id"])).fetchall()
        result = None
        for run in family:
            written = None
            if run["status"] not in TERMINAL:
                # When every chunk is saved, nothing later would write the text again.
                values = self._respelled(db, run, script) or {"script": script}
                db.execute(f"UPDATE runs SET {','.join(f'{key}=?' for key in values)} WHERE id=?",
                           (*values.values(), run["id"]))
                written = run["id"]
            elif run["status"] == "done" and (run["id"] == chosen["id"] or run["edited_text"] is None):
                written = self._respell(db, run, script)
            if run["id"] == chosen["id"]:
                if not written:
                    return None
                result = written
        return result

    def change_script(self, note_id: str, run_id: str, script: str) -> bool | None:
        with self.connection(write=True) as db:
            chosen = db.execute("SELECT * FROM runs WHERE note_id=? AND id=?", (note_id, run_id)).fetchone()
            if not chosen:
                return None
            changed = self._write_family(db, chosen, script) is not None
            if changed:
                self.changed(db, note_id)
        return changed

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
                db.execute("INSERT OR IGNORE INTO removals VALUES (?)", (note_id,))
                self.changed(db, note_id, "deleted")
        if deleted:
            self.remove_files()
        return bool(deleted)

    def remove_files(self) -> None:
        """Remove the audio of deleted Notes, including any that a crash left behind."""
        with self.connection() as db:
            pending = [row["note_id"] for row in db.execute("SELECT note_id FROM removals")]
        for note_id in pending:
            self.original(note_id).unlink(missing_ok=True)
        fsync_directory(self.originals)
        with self.connection(write=True) as db:
            db.executemany("DELETE FROM removals WHERE note_id=?", [(note_id,) for note_id in pending])
        for path in self.originals.glob(".incoming-*"):
            try:
                if path.stat().st_mtime < time.time() - 86400:
                    path.unlink()
            except FileNotFoundError:
                pass

    def _note(self, db: sqlite3.Connection, row: sqlite3.Row, forecasts: dict) -> dict:
        note = dict(row)
        runs = db.execute(
            """SELECT r.*, COALESCE(parent.rowid, r.rowid) AS run_order
               FROM runs AS r LEFT JOIN runs AS parent ON parent.id=r.preview_for
               WHERE r.note_id=? ORDER BY run_order DESC, r.preview_for IS NOT NULL, r.rowid DESC""",
            (row["id"],),
        ).fetchall()
        primary = runs[0]
        shown = next((run for run in runs if run["status"] == "done"), None)
        note.update(
            status=primary["status"],
            shown_transcript_id=shown["id"] if shown else None,
            transcripts=[self._transcript(run, forecasts.get(run["id"])) for run in runs],
            created_at=timestamp(row["created_at"]),
            updated_at=timestamp(row["updated_at"]),
        )
        return note

    @staticmethod
    def _transcript(row: sqlite3.Row, forecast: dict | None = None) -> dict:
        keys = (
            "id status engine actual_engine language detected_language quality model_id model_revision text "
            "edited_text translation error fallback_reason attempts chunks_done chunks_total elapsed_seconds urgency"
        )
        result = {key: row[key] for key in keys.split()}
        result.update(
            script=row["output_script"] or row["script"],
            requested_script=row["script"],
            due_at=timestamp(row["due_at"]),
            estimated_ready_at=(forecast or {}).get("estimated_ready_at"),
            queue_position=(forecast or {}).get("queue_position"),
            is_preview=row["preview_for"] is not None,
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
            return self._note(db, row, self._forecast(db)[0]) if row else None

    def list_notes(self, query: str, limit: int, offset: int, *, summary: bool = False) -> list[dict]:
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
            forecasts, _, _ = self._forecast(db)
            notes = [self._note(db, row, forecasts) for row in rows]
        if summary:
            for run in (run for note in notes for run in note["transcripts"]):
                run["segments"] = []
                for key in ("text", "edited_text", "translation"):
                    run[key] = run[key] and run[key][:SUMMARY_CHARACTERS]
        return notes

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
        self._notify_terminal(db, job["id"], values.get("status"))

    @staticmethod
    def _notify_terminal(db: sqlite3.Connection, run_id: str, status: str | None) -> None:
        if status in ("done", "failed"):
            from .push import enqueue_push

            enqueue_push(db, run_id, status, time.time())

    def progress(self, job: dict, **values) -> None:
        with self.connection(write=True) as db:
            self._update_claim(db, job, values)

    def heartbeat(self, runs: list[dict], lane: str | None = None) -> None:
        with self.connection(write=True) as db:
            now = time.time()
            if lane:
                self._mark_lane(db, lane, now)
            for job in runs:
                db.execute(
                    "UPDATE runs SET lease_until=? WHERE id=? AND lease_token=? AND lease_until>?",
                    (now + self.config.lease_seconds, job["id"], job["lease_token"], now),
                )

    def held(self, jobs: list[dict]) -> set[str]:
        """The Runs this worker may still work on. Cancelling or deleting ends a claim at once."""
        with self.connection(snapshot=True) as db:
            now = time.time()
            return {job["id"] for job in jobs if db.execute(
                "SELECT 1 FROM runs WHERE id=? AND lease_token=? AND lease_until>?", (job["id"], job["lease_token"], now)
            ).fetchone()}

    @staticmethod
    def _covered(attempt: dict | sqlite3.Row) -> float:
        return attempt["chunks_done"] / attempt["chunks_total"] if attempt["chunks_total"] else 0

    def _best_attempt(self, db: sqlite3.Connection, run_id: str) -> dict:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return {}
        current = {key: row[key] for key in ATTEMPT}
        earlier = json.loads(row["earlier"]) if row["earlier"] else None
        return earlier if earlier and self._covered(earlier) > self._covered(current) else current

    def _failure(self, job: dict, message: str, *, retry: bool, fallback: bool) -> dict:
        values = {"error": message, "lease_token": None, "lease_until": None}
        now = time.time()
        if retry and job["route_attempts"] < self.config.max_attempts:
            status = "waiting_for_gpu" if gpu_lane(job["route_engine"], job["route_quality"]) else "queued"
            backoff = self.config.retry_seconds * 2 ** (job["route_attempts"] - 1)
            return values | {"status": status, "ready_at": now + backoff}
        if fallback:
            if job["route_engine"] != "local":
                return values | self._fallback_values(job, message, "better", now)
            quality = "better" if job["route_quality"] == "best" else job["route_quality"]
            if job["route_variant"] == 0:
                alternate = self.config.fallback_model(quality, job["language"])
                if alternate:
                    reason = f"Using {alternate.id} as the Local Fallback. {message}"
                    return values | {
                        "status": "queued", "route_variant": 1, "ready_at": now, "route_attempts": 0,
                        "fallback_reason": f"{job['fallback_reason']} {reason}" if job["fallback_reason"] else reason,
                    }
                if quality != "quick":
                    return values | self._fallback_values(job, message, "quick", now)
        return values | {
            "status": "failed", "finished_at": now, "elapsed_seconds": now - job["started_at"],
        }

    @staticmethod
    def _fallback_values(job: dict, message: str, quality: str, now: float) -> dict:
        return {
            "status": "queued", "route_engine": "local", "route_quality": quality,
            "fallback_reason": f"{job['route_engine']} could not finish. Using Local {quality.title()}. {message}",
            "ready_at": now, "route_attempts": 0, "route_variant": 0,
        }

    def fail(self, job: dict, message: str, *, retry: bool = True, fallback: bool = True) -> None:
        with self.connection(write=True) as db:
            values = self._failure(job, message, retry=retry, fallback=fallback)
            if values["status"] == "failed":
                values |= self._best_attempt(db, job["id"])
            self._update_claim(db, job, values)

    def claim(self, *, gpu: bool = False) -> list[dict]:
        with self.connection(write=True) as db:
            now = time.time()
            expired = db.execute("SELECT * FROM runs WHERE lease_until<=?", (now,)).fetchall()
            for row in expired:
                job = dict(row)
                values = self._failure(job, "The worker stopped. Resuming saved chunks.", retry=True, fallback=True)
                if values["status"] == "failed":
                    values |= self._best_attempt(db, job["id"])
                updates = ", ".join(f"{name}=?" for name in values)
                db.execute(f"UPDATE runs SET {updates} WHERE id=?", (*values.values(), job["id"]))
                self.changed(db, job["note_id"])
                self._notify_terminal(db, job["id"], values["status"])
            if gpu:
                rows = [dict(row) for row in db.execute(
                    """SELECT r.*, n.duration_seconds, n.size_bytes, n.filename FROM runs r
                       JOIN notes n ON n.id=r.note_id
                       WHERE r.status='waiting_for_gpu' AND r.ready_at<=? AND r.lease_token IS NULL
                       ORDER BY r.due_at, r.created_at, r.rowid LIMIT ?""",
                    (now, self.config.kaggle_batch_size),
                )]
                start_at = batch_start(self.config, rows, now)
                if start_at is None or start_at > now:
                    return []
            else:
                rows = db.execute(
                    """SELECT * FROM runs WHERE status='queued' AND ready_at<=?
                       ORDER BY due_at, created_at, (preview_for IS NULL), rowid LIMIT 1""",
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

    @staticmethod
    def _mark_lane(db: sqlite3.Connection, lane: str, now: float) -> None:
        db.execute(
            "INSERT INTO worker_lanes VALUES (?, ?) ON CONFLICT(lane) DO UPDATE SET seen_at=excluded.seen_at",
            (lane, now),
        )

    def mark_lane(self, lane: str) -> None:
        with self.connection(write=True) as db:
            self._mark_lane(db, lane, time.time())

    def lane_activity(self, db: sqlite3.Connection) -> dict[str, float | None]:
        seen = {"local": None, "kaggle": None}
        seen.update({row["lane"]: row["seen_at"] for row in db.execute("SELECT lane, seen_at FROM worker_lanes")})
        return seen

    def _forecast(self, db: sqlite3.Connection) -> tuple[dict, list[dict], dict]:
        now = time.time()
        rows = [dict(row) for row in db.execute(
            """SELECT r.*, n.filename, n.size_bytes, n.duration_seconds FROM runs AS r
               JOIN notes AS n ON n.id=r.note_id WHERE r.status NOT IN ('done','failed','cancelled')
               ORDER BY r.lease_token IS NULL, r.due_at, r.created_at, r.preview_for IS NULL, r.rowid"""
        )]
        local = [row for row in rows if not gpu_lane(row["route_engine"], row["route_quality"])]
        gpu = [row for row in rows if gpu_lane(row["route_engine"], row["route_quality"])]
        gpu_active = any(row["lease_token"] and row["lease_until"] > now for row in gpu)
        gpu_waiting = [row for row in gpu if not row["lease_token"]]
        gpu_start = batch_start(self.config, gpu_waiting[:self.config.kaggle_batch_size], now)
        local_clock = now
        gpu_clock = now if gpu_active else gpu_start or now
        waiting = SessionCount(self.config)
        forecasts = {}
        for position, row in enumerate(local, 1):
            local_clock = max(local_clock, row["ready_at"]) + remaining(self.config, row)
            forecasts[row["id"]] = {"queue_position": position, "estimated_ready_at": timestamp(local_clock)}
        for position, row in enumerate(gpu, 1):
            if not row["lease_token"]:
                gpu_clock += waiting.add(row) * self.config.kaggle_setup_seconds
            gpu_clock = max(gpu_clock, row["ready_at"]) + remaining(self.config, row)
            forecasts[row["id"]] = {"queue_position": position, "estimated_ready_at": timestamp(gpu_clock)}
        used = db.execute(
            "SELECT COALESCE(SUM(seconds),0) FROM kaggle_usage WHERE started_at>?", (now - 86400,)
        ).fetchone()[0]
        return forecasts, rows, {
            "enabled": "kaggle" in self.config.engines or self.config.fake,
            "active": gpu_active, "next_start_at": timestamp(gpu_start),
            "hours_left_today": round(max(0, self.config.kaggle_daily_hours - used / 3600), 3),
        }

    def queue(self) -> dict:
        with self.connection(snapshot=True) as db:
            estimates, rows, gpu = self._forecast(db)
            seen = self.lane_activity(db)
        return {
            "items": [
                {key: row[key] for key in ("note_id", "filename", "quality", "urgency", "status")}
                | {"transcript_id": row["id"], "due_at": timestamp(row["due_at"])} | estimates[row["id"]]
                for row in rows
            ],
            "gpu": gpu, "worker_seen_at": timestamp(max((value for value in seen.values() if value), default=None)),
            "lanes_seen_at": {lane: timestamp(value) for lane, value in seen.items()},
        }

    def change_urgency(self, note_id: str, run_id: str, urgency: Urgency) -> bool | None:
        with self.connection(write=True) as db:
            row = db.execute("SELECT status FROM runs WHERE note_id=? AND id=?", (note_id, run_id)).fetchone()
            if not row:
                return None
            if row["status"] in TERMINAL:
                return False
            db.execute(
                """UPDATE runs SET urgency=?, due_at=? WHERE (id=? OR preview_for=?)
                   AND status NOT IN ('done','failed','cancelled')""",
                (urgency, time.time() + URGENCY_SECONDS[urgency], run_id, run_id),
            )
            self.changed(db, note_id)
        return True

    def cancel(self, note_id: str, run_id: str) -> bool | None:
        with self.connection(write=True) as db:
            row = db.execute("SELECT status FROM runs WHERE note_id=? AND id=?", (note_id, run_id)).fetchone()
            if not row:
                return None
            if row["status"] == "cancelled":
                return True
            if row["status"] in TERMINAL:
                return False
            now = time.time()
            for run in db.execute("SELECT id FROM runs WHERE (id=? OR preview_for=?) AND earlier IS NOT NULL "
                                  "AND status NOT IN ('done','failed','cancelled')", (run_id, run_id)).fetchall():
                values = self._best_attempt(db, run["id"])
                db.execute(f"UPDATE runs SET {','.join(f'{key}=?' for key in values)} WHERE id=?",
                           (*values.values(), run["id"]))
            db.execute(
                """UPDATE runs SET status='cancelled', lease_token=NULL, lease_until=NULL, finished_at=?,
                   elapsed_seconds=?-started_at WHERE (id=? OR preview_for=?)
                   AND status NOT IN ('done','failed','cancelled')""",
                (now, now, run_id, run_id),
            )
            self.changed(db, note_id)
        return True

    def local_pause_needed(self, run: dict) -> bool:
        with self.connection(snapshot=True) as db:
            current = db.execute(
                "SELECT due_at FROM runs WHERE id=? AND lease_token=? AND lease_until>?",
                (run["id"], run["lease_token"], time.time()),
            ).fetchone()
            if current is None:
                raise LeaseLost
            return db.execute(
                """SELECT 1 FROM runs WHERE status='queued'
                   AND ready_at<=? AND due_at<? LIMIT 1""",
                (time.time(), current["due_at"]),
            ).fetchone() is not None

    def prepare(self, job: dict, duration: float, plan: list, model_id: str, revision: str,
                status: str = "transcribing") -> list[dict]:
        with self.connection(write=True) as db:
            plan_json = json.dumps(plan)
            if (job["actual_engine"], job["model_id"], job["model_revision"], job["chunk_plan"]) != (
                job["route_engine"], model_id, revision, plan_json
            ):
                # The text already written stays readable until this attempt has some of its own.
                best = self._best_attempt(db, job["id"])
                db.execute("DELETE FROM chunks WHERE run_id=?", (job["id"],))
                self._update_claim(db, job, {
                    "chunks_done": 0, "earlier": json.dumps(best) if best.get("chunks_done") else None,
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

    def script(self, job: dict) -> str:
        with self.connection() as db:
            row = db.execute("SELECT script FROM runs WHERE id=?", (job["id"],)).fetchone()
        if not row:
            raise LeaseLost
        return row["script"]

    def save_chunk(self, job: dict, index: int, payload: dict, script: str, **summary) -> bool:
        """Return False, saving nothing, if the person chose another Script while this was written."""
        with self.connection(write=True) as db:
            if not db.execute("SELECT 1 FROM runs WHERE id=? AND script=?", (job["id"], script)).fetchone():
                return False
            self._update_claim(db, job, summary)
            db.execute(
                """INSERT INTO chunks(run_id,chunk_index,result) VALUES(?,?,?)
                   ON CONFLICT(run_id,chunk_index) DO UPDATE SET result=excluded.result""",
                (job["id"], index, json.dumps(payload, ensure_ascii=False)),
            )
        return True

    def yield_claim(self, job: dict, *, gpu: bool = False) -> None:
        self.progress(
            job, status="waiting_for_gpu" if gpu else "queued", lease_token=None, lease_until=None,
            attempts=job["attempts"] - 1, route_attempts=job["route_attempts"] - 1, ready_at=time.time(),
        )

    def finish(self, job: dict) -> None:
        now = time.time()
        self.progress(
            job, status="done", error=None, earlier=None, finished_at=now, elapsed_seconds=now - job["started_at"],
            lease_token=None, lease_until=None,
        )
