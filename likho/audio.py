from __future__ import annotations

import json
import math
import re
import subprocess
import unicodedata
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .recognition import Cue, Result

RATE = 16_000
ENERGY_BLOCK = RATE // 10
SILENCE_RMS = 32


class AudioError(Exception):
    """The source cannot yield audio for any engine."""


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    core_start: int
    core_end: int


@dataclass
class Audio:
    path: Path
    frames: int
    energy: list[float]

    @property
    def duration(self) -> float:
        return self.frames / RATE

    def windows(self, *, overlap: bool, seconds: int = 24) -> list[Window]:
        # Keep a full window under the synchronous providers' 30-second limit.
        core_max = seconds * RATE
        pad = 2 * RATE if overlap else 0
        windows = []
        start = 0
        while self.frames - start > core_max:
            earliest = (start + core_max - 3 * RATE) // ENERGY_BLOCK
            ideal = (start + core_max) // ENERGY_BLOCK
            # Choose the quietest tenth of a second, preferring the end on ties.
            quiet = min(range(earliest, ideal + 1), key=lambda i: (self.energy[i], -i))
            end = quiet * ENERGY_BLOCK
            windows.append(Window(max(0, start - pad), end + pad if end + pad < self.frames else self.frames,
                                  start, end))
            start = end
        windows.append(Window(max(0, start - pad), self.frames, start, self.frames))
        return windows

    def quiet(self, span: Window) -> bool:
        first = span.start // ENERGY_BLOCK
        last = math.ceil(span.end / ENERGY_BLOCK)
        return max(self.energy[first:last], default=0) < SILENCE_RMS

    def read(self, span: Window) -> bytes:
        with wave.open(str(self.path), "rb") as audio:
            audio.setpos(span.start)
            return audio.readframes(span.end - span.start)


def write_wav(path: Path, samples: bytes) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(samples)


def decode(source: Path, destination: Path, max_seconds: int) -> Audio:
    try:
        with source.open("rb") as incoming:
            process = subprocess.run(
                ["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-xerror", "-threads", "1",
                 "-protocol_whitelist", "fd,pipe", "-i", "fd:", "-map", "0:a:0", "-vn", "-sn", "-dn",
                 "-t", str(max_seconds + 0.1), "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le",
                 "-threads", "1", "-f", "wav", "-y", str(destination)],
                stdin=incoming, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=max(30, min(600, max_seconds / 12)), check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise AudioError("The file took too long to decode.") from exc
    if process.returncode:
        if b"No space left" in process.stderr:
            raise OSError("Likho has no space to prepare audio.")
        if b"Protocol not found" in process.stderr and b"fd:" in process.stderr:
            raise OSError("Likho requires an FFmpeg build with the seekable fd protocol.")
        raise AudioError("No readable audio track. The file may be corrupt or contain no audio.")

    with wave.open(str(destination), "rb") as wav:
        frames = wav.getnframes()
        if frames > RATE * max_seconds:
            raise AudioError(f"The audio is longer than the {max_seconds:,}-second limit.")
        if not frames:
            raise AudioError("The audio track is empty.")
        levels = []
        while pcm := wav.readframes(ENERGY_BLOCK):
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
            levels.append(float(np.sqrt(np.mean(samples * samples))))
    if max(levels, default=0) < SILENCE_RMS:
        raise AudioError("The audio is silent.")
    return Audio(destination, frames, levels)


def _key(text: str) -> str:
    return "".join(char.casefold() for char in text if unicodedata.category(char)[0] in "LMN")


def _absolute(parts: list[Cue], window: Window) -> list[Cue]:
    offset = window.start / RATE
    duration = (window.end - window.start) / RATE
    absolute = []
    for cue in parts:
        if not cue.text.strip() or not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            continue
        start = min(duration, max(0, cue.start))
        end = min(duration, max(start, cue.end))
        if end > start:
            absolute.append(Cue(offset + start, offset + end, cue.text))
    return absolute


def _middle(cue: Cue) -> float:
    return (cue.start + cue.end) / 2


def _anchor(left: list[Cue], right: list[Cue], seam: float) -> tuple[int, int] | None:
    candidates = []
    a_keys, b_keys = [_key(cue.text) for cue in left], [_key(cue.text) for cue in right]
    for i, cue_a in enumerate(left):
        a_time = _middle(cue_a)
        if not a_keys[i] or abs(a_time - seam) > 1.6:
            continue
        for j, cue_b in enumerate(right):
            b_time = _middle(cue_b)
            if a_keys[i] != b_keys[j] or abs(a_time - b_time) > 0.65 or abs(b_time - seam) > 1.6:
                continue
            # Repeated words are ambiguous. Prefer an anchor with a matching neighbor, then time.
            neighbors = sum(
                0 <= i + side < len(a_keys) and 0 <= j + side < len(b_keys)
                and bool(a_keys[i + side]) and a_keys[i + side] == b_keys[j + side]
                for side in (-1, 1)
            )
            score = (abs(a_time - seam) + abs(b_time - seam)) / 2 + abs(a_time - b_time) - neighbors * 0.3
            candidates.append((score, i, j))
    if candidates:
        _, i, j = min(candidates)
        return i, j
    return None


def _text(cues: list[Cue]) -> str:
    return re.sub(r"\s+([,.;:!?%।॥])", r"\1", " ".join(cue.text.strip() for cue in cues))


def _group(parts: list[Cue]) -> list[Cue]:
    groups, current = [], []
    for part in parts:
        if current and (part.start - current[-1].end > 0.75 or
                        part.end - current[0].start > 6 or len(current) >= 14):
            groups.append(Cue(current[0].start, current[-1].end, _text(current)))
            current = []
        current.append(part)
    if current:
        groups.append(Cue(current[0].start, current[-1].end, _text(current)))
    return groups


def joined(windows: list[Window], results: dict[int, Result], *, translate: bool = False) -> list[Cue]:
    tracks = {}
    for index, result in results.items():
        words = result.translated_words if translate else result.words
        segments = result.translated_segments if translate else result.segments
        span = windows[index]
        parts = _absolute(words or segments, span)
        indices = [i for i, part in enumerate(parts) if span.core_start / RATE <= _middle(part) < span.core_end / RATE]
        before = sum(_middle(part) < span.core_start / RATE for part in parts)
        tracks[index] = [parts, indices[0] if indices else before, indices[-1] + 1 if indices else before, bool(words)]

    for index in sorted(tracks):
        left, right = tracks.get(index - 1), tracks[index]
        if not left or not left[3] or not right[3]:
            continue
        seam = windows[index].core_start / RATE
        if windows[index].start == windows[index].core_start:
            continue
        if anchor := _anchor(left[0], right[0], seam):
            a, b = anchor
            left[2] = a + 1
            right[1] = b + 1

    output = []
    for index in sorted(tracks):
        parts, start, end, word_track = tracks[index]
        clipped = []
        for part in parts[start:end]:
            preceding = clipped[-1].end if clipped else output[-1].end if output else 0
            cue_start = max(part.start, preceding)
            cue_end = max(part.end, cue_start + 0.001)
            clipped.append(Cue(cue_start, cue_end, part.text.strip()))
        output.extend(_group(clipped) if word_track else clipped)
    return output


def romanize(text: str) -> str:
    from indic_transliteration import sanscript

    # Convert only Devanagari runs so code-switched English keeps its spelling.
    def convert(match: re.Match) -> str:
        source = match[0].replace("।", ".").replace("॥", ".")
        output = sanscript.transliterate(source, sanscript.DEVANAGARI, sanscript.IAST)
        output = output.translate(str.maketrans({"ā": "aa", "ī": "ee", "ū": "oo", "ś": "sh", "ṣ": "sh"}))
        output = output.replace("ṃ", "n").replace("ṁ", "n").replace("~", "n")
        output = re.sub(r"([bcdfghjklmnpqrstvwxyzṅñṭḍṇṛḷ])a\b", r"\1", output)
        return "".join(c for c in unicodedata.normalize("NFKD", output) if not unicodedata.combining(c))

    return re.sub(r"[\u0900-\u097f]+", convert, text)


def summarize(windows: list[Window], results: dict[int, Result], script: str, translate: bool) -> dict:
    cues = joined(windows, results)
    if script == "roman":
        cues = [Cue(part.start, part.end, romanize(part.text)) for part in cues]
    text = _text(cues)
    detected = [
        result.language for _, result in sorted(results.items())
        if result.language and (result.words or result.segments)
    ]
    language = max(dict.fromkeys(detected), key=detected.count) if detected else None
    if re.search(r"[\u0900-\u097f]", text):
        output_script = "devanagari"
    elif re.search(r"[A-Za-z]", text):
        output_script = "roman"
    else:
        output_script = "auto"
    return {
        "text": text, "segments": json.dumps([asdict(cue) for cue in cues], ensure_ascii=False),
        "detected_language": language,
        "output_script": output_script, "chunks_done": len(results),
        "translation": _text(joined(windows, results, translate=True)) or None if translate else None,
    }

