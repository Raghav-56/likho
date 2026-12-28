"""Small recognition protocol shared by the worker and Kaggle workload."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from unicodedata import category


class EngineError(Exception):
    def __init__(self, message: str, *, retry: bool = True, fallback: bool = True):
        super().__init__(message)
        self.retry = retry
        self.fallback = fallback


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


@dataclass
class Result:
    language: str | None = None
    words: list[Cue] = field(default_factory=list)
    segments: list[Cue] = field(default_factory=list)
    translated_words: list[Cue] = field(default_factory=list)
    translated_segments: list[Cue] = field(default_factory=list)
    speech_detected: bool = False

    def pack(self) -> dict:
        return asdict(self)

    @classmethod
    def unpack(cls, payload: dict) -> Result:
        return cls(payload.get("language"), speech_detected=bool(payload.get("speech_detected")), **{
            name: [Cue(float(part["start"]), float(part["end"]), str(part["text"])) for part in payload.get(name, [])]
            for name in ("words", "segments", "translated_words", "translated_segments")
        })


def whisper_language(language: str) -> str | None:
    return {"auto": None, "hinglish": "hi"}.get(language, language)


def transcribe_whisper(model, samples, *, language: str | None, beam_size: int,
                       translate: bool = False, initial_prompt: str | None = None) -> Result:
    def infer(task: str, detected_language: str | None, prompt: str | None):
        iterator, info = model.transcribe(
            samples,
            language=detected_language,
            task=task,
            beam_size=beam_size,
            temperature=0,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 220},
            word_timestamps=True,
            hallucination_silence_threshold=1.5,
            initial_prompt=prompt,
        )
        words, segments = [], []
        for segment in iterator:
            if not segment.text.strip():
                continue
            segments.append(Cue(segment.start, segment.end, segment.text))
            words.extend(Cue(word.start, word.end, word.word) for word in (segment.words or ()))
        return info.language, words, segments, info.duration_after_vad > 0

    detected, words, segments, speech = infer("transcribe", language, initial_prompt)
    result = Result(detected if segments else None, words, segments, speech_detected=speech)
    if translate and segments:
        if detected == "en":
            result.translated_words, result.translated_segments = words, segments
        else:
            _, result.translated_words, result.translated_segments, _ = infer("translate", detected, None)
    return result


def detect_language(model, samples, **options) -> Result:
    """Tell English from Hindi. Hinglish counts as Hindi, and Whisper often calls spoken Hindi Urdu."""
    _, _, scores = model.detect_language(samples)
    scores = dict(scores)
    hindi = scores.pop("hi", 0) + scores.pop("ur", 0)
    best = max(scores, key=scores.get)
    if hindi >= scores[best]:
        return Result("hi")
    return Result("en" if best == "en" else None)


def speech_span(samples) -> tuple[int, int] | None:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_speech_duration_ms=200, max_speech_duration_s=26,
                         min_silence_duration_ms=500, speech_pad_ms=300)
    spans = get_speech_timestamps(samples, options)
    return (spans[0]["start"], spans[-1]["end"]) if spans else None


def invalid_output(result: Result) -> str | None:
    text = " ".join(cue.text for cue in result.segments) or " ".join(cue.text for cue in result.words)
    tokens = ["".join(char for char in token.casefold() if category(char)[0] in "LMN") for token in text.split()]
    tokens = [token for token in tokens if token]
    if result.speech_detected and not tokens:
        return "The model detected speech but returned no text."
    for size in range(1, min(12, len(tokens) // 4) + 1):
        for index in range(len(tokens) - 4 * size + 1):
            phrase = tokens[index:index + size]
            if phrase * 4 == tokens[index:index + 4 * size]:
                return "The model repeated the same phrase four times."
    return None
