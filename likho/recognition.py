"""Small recognition protocol shared by the worker and Kaggle workload."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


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

    def pack(self) -> dict:
        return asdict(self)

    @classmethod
    def unpack(cls, payload: dict) -> Result:
        return cls(payload.get("language"), **{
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
        return info.language, words, segments

    detected, words, segments = infer("transcribe", language, initial_prompt)
    result = Result(detected if segments else None, words, segments)
    if translate and segments:
        if detected == "en":
            result.translated_words, result.translated_segments = words, segments
        else:
            _, result.translated_words, result.translated_segments = infer("translate", detected, None)
    return result
