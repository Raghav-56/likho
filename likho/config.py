from __future__ import annotations

import os
import re
import secrets
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

Language = Literal["auto", "en", "hi", "hinglish"]
Script = Literal["auto", "devanagari", "roman"]
Quality = Literal["quick", "better", "best"]
Urgency = Literal["now", "hour", "day"]
EngineId = Literal["local", "kaggle", "openai", "sarvam", "fake"]


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Language = "auto"
    script: Script = "auto"
    quality: Quality = "quick"
    urgency: Urgency = "hour"
    translate: bool = False
    preview: bool = True


class ChoicesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Language | None = None
    script: Script | None = None
    quality: Quality | None = None
    urgency: Urgency | None = None
    translate: bool | None = None
    preview: bool | None = None


class RunRequest(ChoicesPatch):
    engine: EngineId | None = None


class Choices(Defaults):
    engine: EngineId


@dataclass(frozen=True)
class Model:
    id: str
    revision: str
    compute_type: str = "int8"
    beam_size: int = 1
    translation: bool = True
    path: str | None = None
    inference_language: str | None = None
    initial_prompt: str | None = None
    runtime: str = "faster-whisper"
    realtime_factor: float = 0.25
    license: str = "MIT"


@dataclass(frozen=True)
class Config:
    directory: Path
    max_bytes: int = 200_000_000
    max_seconds: int = 10_800
    lease_seconds: float = 45
    retry_seconds: float = 3
    max_attempts: int = 3
    poll_seconds: float = 0.5
    idle_seconds: int = 900
    threads: int = 2
    openai_wait_seconds: int = 180
    fake: bool = False
    fake_delay: float = 0
    fake_fail: bool = False
    openai_url: str = "https://api.openai.com/v1"
    openai_key: str = ""
    openai_model: str = "whisper-1"
    openai_translation_model: str = ""
    sarvam_key: str = ""
    sarvam_model: str = "saaras:v4"
    kaggle_notebook: str = ""
    kaggle_project: Path = Path.home() / "kaggle-compute"
    kaggle_daily_hours: float = 2
    kaggle_batch_size: int = 4
    kaggle_batch_seconds: int = 20
    kaggle_setup_seconds: int = 300
    kaggle_start_timeout: int = 180
    kaggle_run_timeout: int = 900
    push_subject: str = "mailto:likho@localhost"
    telegram_token: str = ""
    telegram_users: tuple[int, ...] = ()
    model_file: Path = Path(__file__).with_name("models.toml")
    model_directory: Path | None = None
    roman_assets: Path | None = None

    @classmethod
    def from_env(cls) -> Config:
        env = os.environ
        state_home = Path(env.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        notebook = env.get("LIKHO_KAGGLE_NOTEBOOK", "")
        if notebook and not re.fullmatch(r"[\w-]+/[\w-]+", notebook, flags=re.ASCII):
            raise ValueError("LIKHO_KAGGLE_NOTEBOOK must be an owner/notebook slug.")
        return cls(
            directory=Path(env.get("LIKHO_DATA_DIR", state_home / "likho")).expanduser().resolve(),
            max_bytes=int(env.get("LIKHO_MAX_BYTES", "200000000")),
            max_seconds=int(env.get("LIKHO_MAX_SECONDS", "10800")),
            lease_seconds=float(env.get("LIKHO_LEASE_SECONDS", "45")),
            retry_seconds=float(env.get("LIKHO_RETRY_SECONDS", "3")),
            threads=int(env.get("LIKHO_THREADS", "2")),
            openai_wait_seconds=int(env.get("LIKHO_WAIT_SECONDS", "180")),
            fake=env.get("LIKHO_FAKE") == "1",
            fake_delay=float(env.get("LIKHO_FAKE_DELAY", "0")),
            fake_fail=env.get("LIKHO_FAKE_FAIL") == "1",
            openai_url=env.get("LIKHO_OPENAI_URL", cls.openai_url).rstrip("/"),
            openai_key=env.get("LIKHO_OPENAI_KEY", ""),
            openai_model=env.get("LIKHO_OPENAI_MODEL", "whisper-1"),
            openai_translation_model=env.get("LIKHO_OPENAI_TRANSLATION_MODEL", ""),
            sarvam_key=env.get("LIKHO_SARVAM_KEY", ""),
            sarvam_model=env.get("LIKHO_SARVAM_MODEL", cls.sarvam_model),
            kaggle_notebook=notebook,
            kaggle_project=Path(env.get("LIKHO_KAGGLE_PROJECT", cls.kaggle_project)).expanduser(),
            kaggle_daily_hours=float(env.get("LIKHO_KAGGLE_DAILY_HOURS", "2")),
            kaggle_batch_size=int(env.get("LIKHO_KAGGLE_BATCH_SIZE", "4")),
            kaggle_batch_seconds=int(env.get("LIKHO_KAGGLE_BATCH_SECONDS", "20")),
            kaggle_setup_seconds=int(env.get("LIKHO_KAGGLE_SETUP_SECONDS", "300")),
            kaggle_start_timeout=int(env.get("LIKHO_KAGGLE_START_TIMEOUT", "180")),
            kaggle_run_timeout=int(env.get("LIKHO_KAGGLE_RUN_TIMEOUT", "900")),
            push_subject=env.get("LIKHO_PUSH_SUBJECT", cls.push_subject),
            telegram_token=env.get("LIKHO_TELEGRAM_TOKEN", ""),
            telegram_users=tuple(int(user) for user in env.get("LIKHO_TELEGRAM_USERS", "").split(",")
                                 if user.strip()),
            model_file=Path(env.get("LIKHO_MODELS", cls.model_file)).expanduser(),
            model_directory=Path(env["LIKHO_MODEL_DIR"]).expanduser() if env.get("LIKHO_MODEL_DIR") else None,
            roman_assets=Path(env["LIKHO_ROMAN_ASSETS"]).expanduser() if env.get("LIKHO_ROMAN_ASSETS") else None,
        )

    def __post_init__(self) -> None:
        if min(self.max_bytes, self.max_seconds, self.lease_seconds, self.max_attempts,
               self.poll_seconds, self.threads, self.kaggle_batch_size,
               self.kaggle_start_timeout, self.kaggle_run_timeout) <= 0:
            raise ValueError("Likho limits and timeouts must be positive.")
        if self.kaggle_daily_hours < 0 or self.kaggle_batch_seconds < 0.0:
            raise ValueError("Kaggle daily hours and batch seconds must be nonnegative.")

    @property
    def engines(self) -> tuple[EngineId, ...]:
        supported: list[EngineId] = ["local"]
        for engine, enabled in (
            ("kaggle", self.kaggle_notebook and self.kaggle_daily_hours),
            ("openai", self.openai_key),
            ("sarvam", self.sarvam_key),
            ("fake", self.fake),
        ):
            if enabled:
                supported.append(engine)
        return tuple(supported)

    def model(self, quality: Quality, language: Language = "auto") -> Model:
        return self._select_model("picks", quality, language)

    def fallback_model(self, quality: Quality, language: Language = "auto") -> Model | None:
        return self._select_model("fallbacks", quality, language)

    def _select_model(self, kind: str, quality: Quality, language: Language) -> Model | None:
        with self.model_file.open("rb") as source:
            table = tomllib.load(source)
        if "models" in table:
            catalog = table[kind]
            key = catalog.get(language, {}).get(quality, catalog.get("auto", {}).get(quality))
            if key is None:
                return None
            fields = dict(table["models"][key])
        elif kind == "picks":
            fields = dict(table.get(language, {}).get(quality, table[quality]))
        else:
            return None
        if not fields.get("path") and self.model_directory:
            saved = self.model_directory / fields["id"].replace("/", "_")
            if saved.is_dir():
                fields["path"] = str(saved)
        return Model(**fields)

    def token(self) -> str:
        if token := os.environ.get("LIKHO_API_TOKEN"):
            return token
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / "token"
        try:
            return path.read_text().strip()
        except FileNotFoundError:
            with tempfile.NamedTemporaryFile(dir=self.directory) as pending:
                pending.write((secrets.token_urlsafe(32) + "\n").encode())
                pending.flush()
                os.fsync(pending.fileno())
                try:
                    os.link(pending.name, path)
                except FileExistsError:
                    pass
                fsync_directory(self.directory)
            return path.read_text().strip()


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
