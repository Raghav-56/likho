from __future__ import annotations

import math

from .config import Config

URGENCY_SECONDS = {"now": 300, "hour": 3600, "day": 86400}
GPU_SESSION_CHUNKS = 96
GPU_CHUNK_SECONDS = 10  # Chunks last up to 12 seconds and end at a pause.
GPU_NOW_LONGEST_WAIT = 60


def gpu_lane(engine: str, quality: str) -> bool:
    return engine == "kaggle" or (engine == "fake" and quality == "best")


def audio_seconds(row: dict) -> float:
    duration = row["duration_seconds"]
    if duration is None:
        duration = max(5, min(10_800, row["size_bytes"] / 8_000))
    if row["chunks_total"]:
        duration *= (row["chunks_total"] - row["chunks_done"]) / row["chunks_total"]
    return duration


def remaining(config: Config, row: dict) -> float:
    audio = audio_seconds(row)
    if row["route_engine"] == "fake":
        return max(1, audio / 24 * config.fake_delay)
    if row["route_engine"] != "local":
        return 5 + audio * 0.54
    language = row["language"]
    if language == "en":
        factor = 0.07
    elif language in ("hi", "hinglish"):
        factor = 0.21
    else:
        factor = 0.21
    return 8 + audio * factor


class SessionCount:
    """Counts the GPU sessions that waiting Runs need when they are filled in order."""

    def __init__(self, config: Config):
        self.config = config
        self.runs = self.chunks = self.sessions = 0

    def add(self, row: dict) -> int:
        """Return how many more sessions this Run needs."""
        if row["route_engine"] != "kaggle":
            return 0
        self.runs += 1
        self.chunks += (row["chunks_total"] - row["chunks_done"] if row["chunks_total"]
                        else math.ceil(audio_seconds(row) / GPU_CHUNK_SECONDS))
        needed = max(math.ceil(self.chunks / GPU_SESSION_CHUNKS), math.ceil(self.runs / self.config.kaggle_batch_size))
        more, self.sessions = needed - self.sessions, needed
        return more


def batch_start(config: Config, rows: list[dict], now: float) -> float | None:
    if not rows:
        return None
    first = rows[0]
    if first["route_engine"] == "kaggle" and "kaggle" not in config.engines:
        return max(now, first["ready_at"])
    sessions = SessionCount(config)
    setup = [sessions.add(row) * config.kaggle_setup_seconds for row in rows]
    if len(rows) >= config.kaggle_batch_size or sessions.chunks >= GPU_SESSION_CHUNKS:
        return max(now, max(row["ready_at"] for row in rows))
    if config.kaggle_batch_seconds == 0:
        return max(now, min(row["ready_at"] for row in rows))
    # Several notes shared together arrive seconds apart. A short wait lets them use one session.
    urgent = [row["ready_at"] for row in rows if row["urgency"] == "now"]
    first_now, last_now = min(urgent, default=now), max(urgent, default=now)
    latest_starts = []
    work = 0
    for row, preparing in zip(rows, setup, strict=True):
        work += preparing + remaining(config, row)
        if row["urgency"] == "now":
            target = min(first_now + GPU_NOW_LONGEST_WAIT, last_now + config.kaggle_batch_seconds)
        else:
            target = row["due_at"] - work
        latest_starts.append(max(row["ready_at"], target))
    return max(now, min(latest_starts))
