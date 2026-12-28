from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import httpx

from .config import Config
from .store import TERMINAL, Store

DEFAULT_PORT = 8765


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(prog="likho", description="Send a voice note and get text back.")
    command.add_argument("--url", default=os.environ.get("LIKHO_URL", f"http://127.0.0.1:{DEFAULT_PORT}"))
    sub = command.add_subparsers(dest="command", required=True)

    send = sub.add_parser("send", help="Upload files for transcription.")
    send.add_argument("files", nargs="+", type=Path)
    send.add_argument("--language", choices=("auto", "en", "hi", "hinglish"))
    send.add_argument("--script", choices=("auto", "devanagari", "roman"))
    send.add_argument("--quality", choices=("quick", "better", "best"))
    send.add_argument("--urgency", choices=("now", "hour", "day"), help="How soon you need the text.")
    send.add_argument("--engine", choices=("local", "kaggle", "openai", "sarvam", "fake"))
    send.add_argument("--translate", action="store_true", default=None)
    send.add_argument("--wait", action="store_true")
    send.add_argument("--timeout", type=float, default=1200, help="Maximum seconds to wait for text.")

    waiting = sub.add_parser("queue", help="See what is waiting, and when each note is due.")
    waiting.add_argument("--json", action="store_true")
    listing = sub.add_parser("list", help="List recent notes.")
    listing.add_argument("--search", default="")
    listing.add_argument("--json", action="store_true")
    show = sub.add_parser("show", help="Read one note.")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")
    serve = sub.add_parser("serve", help="Run the HTTP service on loopback.")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub.add_parser("worker", help="Process queued notes.")
    sub.add_parser("bot", help="Run the Telegram adapter.")
    sub.add_parser("doctor", help="Check local prerequisites.")
    password = sub.add_parser("password", help="Set the web sign-in password.")
    password.add_argument("--file", type=Path, help="Read the password from a file.")
    return command


def checked(response: httpx.Response) -> dict:
    if not response.is_success:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            detail = response.reason_phrase
        raise RuntimeError(f"HTTP {response.status_code}: {detail}")
    return response.json()


def chosen(note: dict) -> dict:
    return next((run for run in note["transcripts"] if run["id"] == note["shown_transcript_id"]),
                note["transcripts"][0])


def print_note(note: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(note, ensure_ascii=False, indent=2))
        return
    print(f'{note["id"]}  {note["status"]}  {note["filename"]}')
    run = chosen(note)
    for message in (run["error"], run["fallback_reason"]):
        if message:
            print(message, file=sys.stderr)
    print(run["text"] if run["edited_text"] is None else run["edited_text"])
    if run["translation"]:
        print(f'\nEnglish translation:\n{run["translation"]}')


def print_queue(queue: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(queue, ensure_ascii=False, indent=2))
        return

    def clock(value: str | None) -> str:
        return datetime.fromisoformat(value).astimezone().strftime("%d %b %H:%M") if value else "unknown"

    for item in queue["items"]:
        print(f'{item["filename"]}  {item["quality"]}  {item["status"]}  '
              f'expected {clock(item["estimated_ready_at"])}  due {clock(item["due_at"])}')
    if not queue["items"]:
        print("Nothing is waiting.")


def send_notes(client: httpx.Client, arg: argparse.Namespace) -> int:
    from .api import MAX_FILES

    options = {}
    for key in ("language", "script", "quality", "urgency", "engine", "translate"):
        if (value := getattr(arg, key)) is not None:
            options[key] = value
    pending = {}
    failed = False
    for index in range(0, len(arg.files), MAX_FILES):
        with ExitStack() as stack:
            files = []
            for path in arg.files[index:index + MAX_FILES]:
                try:
                    handle = stack.enter_context(path.open("rb"))
                except OSError as exc:
                    print(f"{path}: {exc.strerror}", file=sys.stderr)
                    failed = True
                    continue
                files.append(("files", (path.name, handle)))
            if not files:
                continue
            items = checked(client.post("/api/notes", files=files, data=options))["items"]
        for item in items:
            if item["error"]:
                print(f'{item["filename"]}: {item["error"]}', file=sys.stderr)
                failed = True
                continue
            note = item["note"]
            pending[note["id"]] = note
            if not arg.wait:
                print(f'{note["id"]}  {"already saved" if item["duplicate"] else "saved"}  {note["filename"]}')
    if arg.wait:
        expires = time.monotonic() + arg.timeout
        while pending and time.monotonic() < expires:
            for note_id, note in list(pending.items()):
                if note["status"] in TERMINAL:
                    print_note(note)
                    if note["status"] == "failed":
                        print(note["transcripts"][0]["error"] or "Transcription failed.", file=sys.stderr)
                        failed = True
                    del pending[note_id]
                else:
                    pending[note_id] = checked(client.get(f"/api/notes/{note_id}"))
            if pending:
                time.sleep(0.5)
        if pending:
            print("Notes saved and still processing. IDs: " + ", ".join(pending), file=sys.stderr)
            failed = True
    return int(failed)


def doctor(config: Config) -> int:
    store = Store(config)
    ffmpeg = shutil.which("ffmpeg")
    with store.connection() as db:
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
    print(f"Data directory: {store.root}")
    print(f"SQLite {sqlite3.sqlite_version}: {journal.upper()}")
    print(f'FFmpeg: {ffmpeg or "missing"}')
    print(f'faster-whisper: {"installed" if importlib.util.find_spec("faster_whisper") else "install with uv sync --extra local"}')
    print(f"Models: {config.model_file}")
    for quality in ("quick", "better", "best"):
        model = config.model(quality)
        print(f"  {quality}: {model.id} @ {model.revision}")
    print("Engines: " + ", ".join(config.engines))
    print(f'Telegram: {"enabled" if config.telegram_token and config.telegram_users else "off"}')
    if not os.environ.get("LIKHO_API_TOKEN"):
        config.token()
        print(f"API token file: {store.root / 'token'}")
    return int(not ffmpeg or journal != "wal")


def main() -> int:
    arg = parser().parse_args()
    try:
        config = Config.from_env()
        if arg.command == "serve":
            import uvicorn

            from .api import create_app

            uvicorn.run(create_app(config), host="127.0.0.1", port=arg.port, access_log=False)
            return 0
        if arg.command == "worker":
            from .worker import serve_worker

            return serve_worker(config)
        if arg.command == "bot":
            from .telegram import serve_bot

            return serve_bot(config)
        if arg.command == "password":
            from .auth import MAX_PASSWORD_BYTES, Sessions

            if arg.file:
                with arg.file.open("r") as password_file:
                    password = password_file.read(MAX_PASSWORD_BYTES + 2).rstrip("\r\n")
            elif sys.stdin.isatty():
                password = getpass.getpass("Likho password: ")
            else:
                password = sys.stdin.read(MAX_PASSWORD_BYTES + 2).rstrip("\r\n")
            Sessions(Store(config)).set_password(password)
            print("Password set. Existing browser sessions have ended.")
            return 0
        if arg.command == "doctor":
            return doctor(config)

        with httpx.Client(base_url=arg.url, headers={"Authorization": f"Bearer {config.token()}"},
                          timeout=httpx.Timeout(120, connect=10)) as client:
            if arg.command == "send":
                return send_notes(client, arg)
            if arg.command == "list":
                notes = checked(client.get("/api/notes", params={"q": arg.search}))["items"]
                if arg.json:
                    print(json.dumps(notes, ensure_ascii=False, indent=2))
                else:
                    for note in notes:
                        print(f'{note["id"]}  {note["status"]}  {note["filename"]}')
                return 0
            if arg.command == "queue":
                print_queue(checked(client.get("/api/queue")), arg.json)
                return 0
            print_note(checked(client.get(f"/api/notes/{arg.id}")), arg.json)
            return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, ValueError, RuntimeError, httpx.HTTPError) as exc:
        print(f"Likho: {exc}", file=sys.stderr)
        return 1
