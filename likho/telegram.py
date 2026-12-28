from __future__ import annotations

import fcntl
import logging
import signal
import tempfile
from pathlib import Path
from threading import Event
from urllib.parse import quote

import httpx

from .config import Config, RunRequest
from .store import Store, UploadError, validate_choices

LOG = logging.getLogger(__name__)
TELEGRAM_LIMIT = 20_000_000


class TelegramError(Exception):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Telegram Bot API returned HTTP {status}.")


class Bot:
    def __init__(self, config: Config, store: Store, client: httpx.Client):
        self.config = config
        self.store = store
        self.client = client
        self.url = "https://api.telegram.org/bot" + config.telegram_token + "/"
        self.file_url = "https://api.telegram.org/file/bot" + config.telegram_token + "/"
        self.limit = min(config.max_bytes, TELEGRAM_LIMIT)

    def call(self, route: str, data: dict, **kwargs):
        response = self.client.post(self.url + route, data=data, **kwargs)
        if response.is_error:
            raise TelegramError(response.status_code)
        payload = response.json()
        if not payload.get("ok"):
            raise TelegramError(payload.get("error_code", 502))
        return payload["result"]

    def receive(self, update: dict) -> None:
        message = update.get("message", {})
        chat = message.get("chat", {})
        person = message.get("from", {})
        if (chat.get("type") != "private" or person.get("id") not in self.config.telegram_users
                or chat.get("id") != person["id"]):
            return
        media = next((message[key] for key in ("voice", "audio", "video", "video_note", "document") if key in message), None)
        if not media:
            return
        update_id, chat_id = update["update_id"], chat["id"]
        with self.store.connection() as db:
            if db.execute("SELECT 1 FROM telegram_inbox WHERE update_id=?", (update_id,)).fetchone():
                return
        try:
            note_id, run_id = self._download(media)
        except UploadError as exc:
            self.call("sendMessage", {"chat_id": chat_id, "text": str(exc)})
            return
        with self.store.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO telegram_inbox(update_id,chat_id,note_id,run_id) VALUES(?,?,?,?)",
                       (update_id, chat_id, note_id, run_id))

    def _download(self, media: dict) -> tuple[str, str]:
        if (media.get("file_size") or 0) > self.limit:
            raise UploadError(f"This file exceeds the {self.limit:,}-byte Telegram upload limit.")
        try:
            remote = self.call("getFile", {"file_id": media["file_id"]})
        except TelegramError as exc:
            if exc.status == 400:
                raise UploadError("Telegram could not share this file. Upload the original in Likho.") from exc
            raise
        address = self.file_url + quote(remote["file_path"], safe="/")
        name = media.get("file_name") or Path(remote["file_path"]).name
        choices = validate_choices(self.config, self.store.defaults(), RunRequest())
        # A Telegram user who sends a note to this bot has selected it as their upload path.
        with tempfile.TemporaryFile(dir=self.store.scratch) as output, self.client.stream("GET", address) as response:
            if response.is_error:
                raise TelegramError(response.status_code)
            size = 0
            for chunk in response.iter_bytes(128 * 1024):
                size += len(chunk)
                if size > self.limit:
                    raise UploadError(f"This file exceeds the {self.limit:,}-byte Telegram upload limit.")
                output.write(chunk)
            output.seek(0)
            note_id, _, run_id = self.store.save(
                output, name, media.get("mime_type") or "application/octet-stream", choices
            )
        return note_id, run_id

    def reply(self) -> int:
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT i.* FROM telegram_inbox AS i LEFT JOIN runs AS r ON r.id=i.run_id
                   WHERE i.sent=0 AND (r.status IN ('done','failed') OR r.id IS NULL)
                   ORDER BY i.update_id LIMIT 25"""
            ).fetchall()
        for row in rows:
            if row["chat_id"] in self.config.telegram_users:
                try:
                    self._send_result(row["chat_id"], row["note_id"], self.store.run(row["run_id"]))
                except TelegramError as exc:
                    if exc.status not in (400, 403):
                        raise
                    LOG.warning("Telegram could not deliver a reply (%s). The note remains in Likho.", exc.status)
            with self.store.connection(write=True) as db:
                db.execute("UPDATE telegram_inbox SET sent=1 WHERE update_id=?", (row["update_id"],))
        with self.store.connection() as db:
            return db.execute("SELECT count(*) FROM telegram_inbox WHERE sent=0").fetchone()[0]

    def _send_result(self, chat_id: int, note_id: str | None, run: dict | None) -> None:
        if not run:
            text = "The note was deleted in Likho."
        elif run["status"] == "failed":
            text = f"Note saved in Likho as {note_id}. {run['error']}"
        else:
            # Never the hand edit. The same audio may have been edited by someone else in the web app.
            text = run["text"]
            if run["translation"]:
                text += "\n\nEnglish translation:\n" + run["translation"]
            if run["fallback_reason"]:
                text += "\n\n" + run["fallback_reason"]
            text = text or "The transcript is empty."
        if len(text.encode("utf-16-le")) // 2 <= 3900:
            self.call("sendMessage", {"chat_id": chat_id, "text": text})
        else:
            self.call("sendDocument", {"chat_id": chat_id}, files={
                "document": (f"likho-{note_id}.txt", text.encode(), "text/plain"),
            })

    def loop(self, stopping: Event) -> None:
        offset = 0
        failures = 0
        while not stopping.is_set():
            try:
                pending = self.reply()
                updates = self.call("getUpdates", {"offset": offset, "timeout": 4 if pending else 25,
                                                  "allowed_updates": '["message"]'})
                for update in updates:
                    self.receive(update)
                    offset = update["update_id"] + 1
                if not updates:
                    offset = 0
                failures = 0
            except (TelegramError, httpx.HTTPError, OSError, ValueError, KeyError) as exc:
                # HTTPX errors can contain the URL, which contains the bot token.
                LOG.warning("Telegram polling or delivery failed (%s).", type(exc).__name__)
                failures = min(failures + 1, 5)
                stopping.wait(2 ** failures)


def serve_bot(config: Config) -> int:
    if not config.telegram_token or not config.telegram_users:
        print("Telegram is off. Set LIKHO_TELEGRAM_TOKEN and LIKHO_TELEGRAM_USERS to enable it.")
        return 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store = Store(config)
    stopping = Event()

    def stop(signum, frame):
        stopping.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    with (store.root / "telegram.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.error("The Telegram adapter is already running for this data directory.")
            return 1
        with httpx.Client(timeout=httpx.Timeout(40, connect=8)) as client:
            Bot(config, store, client).loop(stopping)
        return 0
