from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import secrets
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, UploadFile
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse

from .auth import SESSION_COOKIE, SESSION_SECONDS, RateLimited, Sessions, same_origin, token_hash
from .config import ChoicesPatch, Config, RunRequest, Script, Urgency
from .push import Endpoint, Push, Subscription
from .store import TERMINAL, Store, UploadError, validate_choices

MAX_FILES = 12
EXPORTS = {
    "txt": "text/plain", "json": "application/json", "srt": "application/x-subrip", "vtt": "text/vtt",
}


class Edit(BaseModel):
    text: Annotated[str | None, Field(max_length=2_000_000)]


class SignIn(BaseModel):
    password: Annotated[str, Field(max_length=1024)]


class RunChange(BaseModel):
    urgency: Urgency | None = None
    script: Script | None = None

    @model_validator(mode="after")
    def one_change(self):
        if (self.urgency is None) == (self.script is None):
            raise ValueError("Send either urgency or script.")
        return self


def cue_time(seconds: float, separator: str) -> str:
    ms = round(max(0, seconds) * 1000)
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    sec, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{sec:02}{separator}{ms:03}"


def render_export(run: dict, kind: str) -> str:
    if kind == "json":
        return json.dumps(run, ensure_ascii=False, indent=2) + "\n"
    if kind == "txt":
        return (run["text"] if run["edited_text"] is None else run["edited_text"]) + "\n"
    separator = "." if kind == "vtt" else ","
    cues = ["WEBVTT\n"] if kind == "vtt" else []
    for index, part in enumerate(run["segments"], 1):
        text = " ".join(part["text"].splitlines())
        if kind == "vtt":
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        times = f'{cue_time(part["start"], separator)} --> {cue_time(part["end"], separator)}'
        cues.append(f"{index}\n{times}\n{text}\n")
    return "\n".join(cues)


class RequestLimits:
    def __init__(self, app, token: str, max_bytes: int, sessions: Sessions):
        self.app = app
        self.token = f"Bearer {token}".encode()
        self.max_bytes = max_bytes
        self.sessions = sessions

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(("/api/", "/v1/")):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        path = scope["path"]
        method = scope["method"]
        signin = path == "/api/session" and method == "POST"
        given = headers.get("authorization", "").encode()
        bearer = secrets.compare_digest(given, self.token)
        cookie = Request(scope).cookies.get(SESSION_COOKIE)
        signed_in = bool(cookie and not bearer and await run_in_threadpool(self.sessions.valid, cookie))
        if not (signin or bearer or signed_in):
            response = JSONResponse({"detail": "Sign in or send a valid API token."}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
            return await response(scope, receive, send)
        if (signin or (signed_in and method not in ("GET", "HEAD", "OPTIONS"))) and not same_origin(scope):
            response = JSONResponse({"detail": "This request must come from the Likho site."}, status_code=403)
            return await response(scope, receive, send)

        if method == "POST" and path in ("/api/notes", "/v1/audio/transcriptions"):
            files = MAX_FILES if path == "/api/notes" else 1
            maximum = self.max_bytes * files + 1024 * 1024
        else:
            maximum = 8 * 1024 * 1024
        length = headers.get("content-length")
        if length and (not length.isdecimal() or int(length) > maximum):
            response = JSONResponse({"detail": "The request exceeds the upload limit."}, status_code=413)
            return await response(scope, receive, send)

        scope.setdefault("state", {})["session"] = cookie if signed_in else None
        size = 0

        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > maximum:
                raise HTTPException(413, "The request exceeds the upload limit.")
            return message

        return await self.app(scope, limited_receive, send)


def _sse(event: str, payload: dict, event_id: int) -> str:
    return f"id: {event_id}\nevent: {event}\ndata: {json.dumps(payload)}\n\n"


WEB = Path(os.environ.get("LIKHO_WEB_DIR") or Path(__file__).resolve().parents[1] / "web/dist").resolve()
CONTENT_POLICY = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                  "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()
    store = Store(config)
    app = FastAPI(title="Likho", docs_url=None, redoc_url=None, openapi_url=None)
    sessions = Sessions(store)
    notifications = Push(store)
    notifications.public_key()
    app.add_middleware(RequestLimits, token=config.token(), max_bytes=config.max_bytes, sessions=sessions)
    # Limit simultaneously spooled multipart bodies on this single-host service.
    upload_slots = asyncio.Semaphore(2)

    def get_note(note_id: str) -> dict:
        if note := store.note(note_id):
            return note
        raise HTTPException(404, "Note not found.")

    def options(request: RunRequest):
        try:
            return validate_choices(config, store.defaults(), request)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def settings() -> dict:
        return store.defaults().model_dump() | {
            "engines": config.engines, "max_bytes": config.max_bytes, "max_seconds": config.max_seconds,
        }

    def save(upload: UploadFile, choices):
        name = upload.filename or "voice-note"
        mime = upload.content_type
        if not mime or mime == "application/octet-stream":
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return store.save(upload.file, name, mime, choices)

    @app.get("/health")
    def health():
        with store.connection() as db:
            activity = store.lane_activity(db)
        now = time.time()
        return {"status": "ok", "lanes": {name: (
            "running" if value and now - value < 60 else "unseen"
        ) for name, value in activity.items()}}

    @app.post("/api/session", status_code=204)
    def open_session(request: Request, body: SignIn):
        try:
            token = sessions.sign_in(body.password, request.client.host if request.client else "unknown")
        except RateLimited as exc:
            raise HTTPException(429, "Too many sign-in attempts. Try again shortly.",
                                headers={"Retry-After": str(exc.retry_after)}) from exc
        if not token:
            raise HTTPException(401, "Incorrect password.")
        response = Response(status_code=204)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True, secure=True, samesite="lax")
        return response

    @app.get("/api/session")
    def read_session():
        return {"signed_in": True}

    @app.delete("/api/session", status_code=204)
    def close_session(request: Request, all: bool = False):
        sessions.revoke(request.cookies.get(SESSION_COOKIE), all_sessions=all)
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, httponly=True, secure=True, samesite="lax")
        return response

    @app.get("/api/settings")
    def get_settings():
        return settings()

    @app.patch("/api/settings")
    def patch_settings(request: ChoicesPatch):
        store.update_defaults(request)
        return settings()

    @app.post("/api/notes", status_code=202)
    async def create_notes(request: Request):
        async with upload_slots, request.form(max_files=MAX_FILES, max_fields=8, max_part_size=4096) as form:
            uploads = form.getlist("files")
            if not uploads or any(not isinstance(file, UploadFile) for file in uploads):
                raise HTTPException(422, "Add one or more files to the files field.")
            parameters = {key: value for key, value in form.items() if key != "files"}
            try:
                choices = await run_in_threadpool(options, RunRequest.model_validate(parameters))
            except ValidationError as exc:
                raise HTTPException(422, "Invalid transcription choices.") from exc
            items = []
            for upload in uploads:
                try:
                    note_id, duplicate, _ = await run_in_threadpool(save, upload, choices)
                    note = await run_in_threadpool(get_note, note_id)
                    items.append({"filename": upload.filename, "duplicate": duplicate, "note": note, "error": None})
                except UploadError as exc:
                    items.append({"filename": upload.filename, "duplicate": False, "note": None, "error": str(exc)})
        return {"items": items}

    @app.get("/api/notes")
    def list_notes(q: Annotated[str, Query(max_length=512)] = "",
                   limit: Annotated[int, Query(ge=1, le=200)] = 50,
                   offset: Annotated[int, Query(ge=0)] = 0,
                   view: Literal["full", "summary"] = "full"):
        return {"items": store.list_notes(q, limit, offset, summary=view == "summary")}

    @app.get("/api/notes/{note_id}")
    def read_note(note_id: str):
        return get_note(note_id)

    @app.post("/api/notes/{note_id}/rerun", status_code=202)
    def rerun(note_id: str, request: RunRequest):
        if not store.rerun(note_id, options(request)):
            raise HTTPException(404, "Note not found.")
        return get_note(note_id)

    @app.patch("/api/notes/{note_id}/transcripts/{run_id}")
    def edit(note_id: str, run_id: str, request: Edit):
        if not store.edit(note_id, run_id, request.text):
            raise HTTPException(404, "Transcript not found.")
        return get_note(note_id)

    @app.patch("/api/notes/{note_id}/runs/{run_id}")
    def change_run(note_id: str, run_id: str, request: RunChange):
        if request.script:
            changed = store.change_script(note_id, run_id, request.script)
        else:
            changed = store.change_urgency(note_id, run_id, request.urgency)
        if changed is None:
            raise HTTPException(404, "Run not found.")
        if not changed:
            raise HTTPException(409, "This Run can no longer be changed.")
        return get_note(note_id)

    @app.post("/api/notes/{note_id}/runs/{run_id}/cancel")
    def cancel_run(note_id: str, run_id: str):
        cancelled = store.cancel(note_id, run_id)
        if cancelled is None:
            raise HTTPException(404, "Run not found.")
        if not cancelled:
            raise HTTPException(409, "The Run has finished.")
        return get_note(note_id)

    @app.get("/api/queue")
    def queue():
        return store.queue()

    @app.delete("/api/notes/{note_id}", status_code=204)
    def delete(note_id: str):
        if not store.delete(note_id):
            raise HTTPException(404, "Note not found.")
        return Response(status_code=204)

    @app.get("/api/notes/{note_id}/audio")
    def audio(note_id: str):
        note = get_note(note_id)
        return FileResponse(store.original(note_id), media_type=note["content_type"],
                            filename=note["filename"], content_disposition_type="inline",
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/notes/{note_id}/export/{kind}")
    def export(note_id: str, kind: str, transcript_id: str | None = None):
        if kind not in EXPORTS:
            raise HTTPException(404, "Export format not found.")
        note = get_note(note_id)
        runs = note["transcripts"]
        run = next((item for item in runs if item["id"] == (transcript_id or note["shown_transcript_id"])), None)
        if transcript_id and not run:
            raise HTTPException(404, "Transcript not found.")
        run = run or next((item for item in runs if item["text"] or item["edited_text"]), None)
        if not run or (run["status"] != "done" and not run["text"] and run["edited_text"] is None):
            raise HTTPException(409, "No transcript text is available yet.")
        stem = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(note["filename"]).stem).strip("._") or "transcript"
        return Response(render_export(run, kind), media_type=EXPORTS[kind],
                        headers={"Content-Disposition": f'attachment; filename="{stem}.{kind}"'})

    @app.get("/api/push/key")
    def push_key():
        return {"key": notifications.public_key()}

    @app.post("/api/push/subscriptions", status_code=204)
    def subscribe(request: Request, subscription: Subscription):
        session = request.state.session
        try:
            notifications.subscribe(subscription, token_hash(session) if session else None)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(status_code=204)

    @app.delete("/api/push/subscriptions", status_code=204)
    def unsubscribe(subscription: Endpoint):
        notifications.remove(subscription.endpoint)
        return Response(status_code=204)

    @app.get("/api/events")
    async def events(request: Request):
        header = request.headers.get("last-event-id", "")
        last_id = int(header) if header.isdecimal() and len(header) < 19 else None
        latest, _ = await run_in_threadpool(store.events)
        session = request.state.session

        async def stream() -> AsyncIterator[str]:
            cursor = latest if last_id is None else last_id
            yield ": connected\n\n"
            last_ping = time.monotonic()
            while not await request.is_disconnected():
                if session and not await run_in_threadpool(sessions.valid, session):
                    return
                high, changes = await run_in_threadpool(store.events, cursor)
                if cursor > high or (changes and changes[0]["id"] > cursor + 1):
                    cursor = high
                    yield _sse("reset", {}, cursor)
                else:
                    for change in changes:
                        cursor = change.pop("id")
                        yield _sse("change", change, cursor)
                if time.monotonic() - last_ping >= 15:
                    yield ": keepalive\n\n"
                    last_ping = time.monotonic()
                if len(changes) < 100:
                    await asyncio.sleep(config.poll_seconds)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/v1/audio/transcriptions")
    async def compatible_transcribe(request: Request):
        model_aliases = {"whisper-1": "quick", "gpt-4o-mini-transcribe": "quick",
                         "quick": "quick", "better": "better", "best": "best"}
        async with upload_slots, request.form(max_files=1, max_fields=12, max_part_size=4096) as form:
            upload = form.get("file")
            if not isinstance(upload, UploadFile):
                raise HTTPException(422, "The file field is required.")
            quality = model_aliases.get(form.get("model", "whisper-1"))
            kind = form.get("response_format", "json")
            if not quality or kind not in ("json", "verbose_json", "text", "srt", "vtt"):
                raise HTTPException(422, "Unsupported model or response format.")
            try:
                temperature = float(form.get("temperature", 0))
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, "Temperature must be 0.") from exc
            if temperature != 0 or any(value != "segment" for value in form.getlist("timestamp_granularities[]")):
                raise HTTPException(422, "Likho supports temperature 0 and segment timestamps.")
            try:
                params = RunRequest(language=form.get("language", "auto"), quality=quality, translate=False)
                choices = await run_in_threadpool(options, params)
                note_id, duplicate, run_id = await run_in_threadpool(save, upload, choices)
                if duplicate:
                    note = await run_in_threadpool(get_note, note_id)
                    match = next((run for run in note["transcripts"] if (
                        run["engine"], run["language"], run["quality"], run["translate"], run["requested_script"]
                    ) == (choices.engine, choices.language, choices.quality, choices.translate, choices.script)
                        and run["status"] not in ("failed", "cancelled")), None)
                    run_id = match["id"] if match else await run_in_threadpool(store.rerun, note_id, choices)
            except ValidationError as exc:
                raise HTTPException(422, "Unsupported language.") from exc
            except UploadError as exc:
                raise HTTPException(422, str(exc)) from exc

        expires = time.monotonic() + config.openai_wait_seconds
        while time.monotonic() < expires:
            run = await run_in_threadpool(store.run, run_id)
            if not run:
                raise HTTPException(404, "Note was deleted.")
            if run["status"] in TERMINAL:
                break
            await asyncio.sleep(config.poll_seconds)
        else:
            raise HTTPException(504, f"Transcription is still queued or running. Note ID: {note_id}")
        if run["status"] == "failed":
            raise HTTPException(422, run["error"] or "Transcription failed.")
        if run["status"] == "cancelled":
            raise HTTPException(409, "The Run was cancelled.")

        if kind == "json":
            return {"text": run["text"]}
        if kind == "verbose_json":
            note = await run_in_threadpool(get_note, note_id)
            return {"text": run["text"], "language": run["detected_language"] or run["language"],
                    "duration": note["duration_seconds"],
                    "segments": [part | {"id": index} for index, part in enumerate(run["segments"])]}
        kind = "txt" if kind == "text" else kind
        return Response(render_export(run | {"edited_text": None}, kind), media_type=EXPORTS[kind])

    @app.post("/share")
    async def missed_share():
        # The installed app answers this itself. Reaching the server means its service worker was not running.
        return RedirectResponse("/send?share=missed", status_code=303)

    @app.get("/{path:path}")
    def web_app(path: str):
        if path.startswith(("api/", "v1/")):
            raise HTTPException(404, "Not found.")
        file = (WEB / path).resolve()
        if not path or not file.is_relative_to(WEB) or not file.is_file():
            if path.startswith("assets/") or not (WEB / "index.html").is_file():
                raise HTTPException(404, "Not found." if path else "The web app is not built. See web/README.md.")
            file = WEB / "index.html"
        fixed = file.parent == WEB / "assets"
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable" if fixed else "no-cache",
            "Content-Security-Policy": CONTENT_POLICY, "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        kind = "application/manifest+json" if file.suffix == ".webmanifest" else None
        return FileResponse(file, headers=headers, media_type=kind)

    return app
