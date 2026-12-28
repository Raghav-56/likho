from __future__ import annotations

import ctypes
import io
import logging
import multiprocessing
import os
import signal
import sys
import time
import wave
from threading import Event

import httpx
import numpy as np

from .audio import RATE
from .config import Config, Model
from .recognition import Cue, EngineError, Result, detect_language, transcribe_whisper, whisper_language
from .transducer import Transducer

LOG = logging.getLogger(__name__)


class Interrupted(Exception):
    pass


def wav_bytes(samples: bytes) -> bytes:
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(samples)
    return data.getvalue()


def _local_model(pipe, spec: Model, threads: int, parent: int) -> None:
    if sys.platform == "linux":
        # The kernel terminates inference if the queue worker is killed.
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0)
        if os.getppid() != parent:
            return
    try:
        if spec.runtime in ("sherpa-streaming", "sherpa-offline"):
            decode = Transducer(spec, threads).transcribe
        elif spec.runtime in ("faster-whisper", "language-id"):
            from functools import partial

            from faster_whisper import WhisperModel

            whisper = WhisperModel(spec.path or spec.id, revision=spec.revision, device="cpu",
                                   cpu_threads=threads, compute_type=spec.compute_type, num_workers=1)
            decode = partial(detect_language if spec.runtime == "language-id" else transcribe_whisper, whisper)
        else:
            raise ValueError("This model requires GPU inference.")
        pipe.send(("ready", None))
        for samples, options in iter(pipe.recv, None):
            audio = np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
            result = decode(audio, **options)
            pipe.send(("result", result))
    except EOFError:
        pass
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        pipe.send(("error", type(exc).__name__))
    finally:
        pipe.close()


class LocalEngine:
    def __init__(self, config: Config, stopping: Event):
        self.config = config
        self.stopping = stopping
        self.model = None
        self.process = None
        self.pipe = None
        self.last_used = 0.0

    def _receive(self, timeout: int) -> Result | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.stopping.is_set():
                self.close()
                raise Interrupted
            if self.pipe.poll(0.2):
                try:
                    state, payload = self.pipe.recv()
                except EOFError:
                    break
                if state != "error":
                    return payload
                self.close()
                raise EngineError(f"The local model failed ({payload}). Check the model files and worker setup.",
                                  retry=payload not in ("ModuleNotFoundError", "ImportError", "ValueError"))
            if not self.process.is_alive():
                break
        self.close()
        raise EngineError("The local model stopped or took too long.")

    def transcribe(self, samples: bytes, job: dict, model: Model) -> Result:
        if job["translate"] and not model.translation and job["language"] != "en":
            raise EngineError("This local model does not support English translation.", retry=False)
        if model != self.model or not self.process or not self.process.is_alive():
            self.close()
            context = multiprocessing.get_context("spawn")
            receiver, sender = context.Pipe()
            self.process = context.Process(target=_local_model, args=(sender, model, self.config.threads, os.getpid()),
                                           name="likho-local-model", daemon=True)
            self.process.start()
            sender.close()
            self.pipe, self.model = receiver, model
            self._receive(600)
        options = {
            "language": whisper_language(model.inference_language or job["language"]),
            "beam_size": model.beam_size, "translate": bool(job["translate"]),
            "initial_prompt": model.initial_prompt,
        }
        try:
            self.pipe.send((samples, options))
        except (BrokenPipeError, EOFError) as exc:
            self.close()
            raise EngineError("The local model stopped.") from exc
        result = self._receive(180)
        self.last_used = time.monotonic()
        return result

    def unload_if_idle(self) -> None:
        if self.model and time.monotonic() - self.last_used >= self.config.idle_seconds:
            self.close()
            LOG.info("Released the idle local model.")

    def close(self) -> None:
        if self.pipe:
            self.pipe.close()
            self.pipe = None
        if self.process:
            self.process.join(0.25)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(2)
            if self.process.is_alive():
                self.process.kill()
                self.process.join()
            self.process.close()
            self.process = None
        self.model = None


class FakeEngine:
    id = "likho/fake"
    revision = "1"

    def __init__(self, config: Config, stopping: Event):
        self.config = config
        self.stopping = stopping

    def transcribe(self, samples: bytes, job: dict) -> Result:
        if self.stopping.wait(self.config.fake_delay):
            raise Interrupted
        if self.config.fake_fail:
            raise EngineError("The fake engine was configured to fail this Run.", retry=False, fallback=False)
        language = "en" if job["language"] == "auto" else job["language"]
        text = "यह एक परीक्षण है।" if language in ("hi", "hinglish") else "This is a test transcript."
        duration = len(samples) / 2 / RATE
        translation = [Cue(0, duration, "This is a test transcript.")] if job["translate"] else []
        return Result(language, segments=[Cue(0, duration, text)], translated_segments=translation)


def _cues(items: list, text_key: str = "text") -> list[Cue]:
    return [Cue(float(item["start"]), float(item["end"]), str(item[text_key])) for item in items]


class HttpEngine:
    def __init__(self, config: Config, client: httpx.Client):
        self.config = config
        self.client = client

    def identity(self, job: dict) -> tuple[str, str]:
        if job["route_engine"] == "sarvam":
            return self.config.sarvam_model, "provider-managed"
        return self.config.openai_model, "provider-managed"

    def _post(self, url: str, key: dict, data: dict, audio: bytes, provider: str) -> dict:
        try:
            response = self.client.post(url, data=data, headers=key, files={"file": ("audio.wav", audio, "audio/wav")})
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError
            return payload
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            retry = status in (408, 425, 429) or status >= 500
            raise EngineError(f"{provider} returned HTTP {status}.", retry=retry) from exc
        except (httpx.RequestError, ValueError) as exc:
            raise EngineError(f"{provider} did not return a usable response.") from exc

    def transcribe(self, samples: bytes, job: dict) -> Result:
        audio = wav_bytes(samples)
        duration = len(samples) / 2 / RATE
        try:
            if job["route_engine"] == "sarvam":
                return self._sarvam(job, audio, duration)
            return self._openai(job, audio, duration)
        except (KeyError, ValueError, TypeError) as exc:
            raise EngineError("The transcription service returned an invalid transcript.") from exc

    def _openai(self, job: dict, audio: bytes, duration: float) -> Result:
        translation_model = self.config.openai_translation_model
        if job["translate"] and not translation_model and job["language"] != "en":
            raise EngineError("Enable an OpenAI-compatible translation model or choose Local.",
                              retry=False, fallback=False)
        key = {"Authorization": f"Bearer {self.config.openai_key}"}
        prefix = self.config.openai_url + "/audio"
        data = {"model": self.config.openai_model, "response_format": "verbose_json"}
        if language := whisper_language(job["language"]):
            data["language"] = language
        payload = self._post(prefix + "/transcriptions", key, data, audio, "The OpenAI-compatible service")
        text = str(payload["text"])
        # Some compatible services support only a single transcript instead of timed parts.
        segments = _cues(payload.get("segments") or []) or ([Cue(0, duration, text)] if text.strip() else [])
        result = Result(payload.get("language") or language, segments=segments)
        if job["translate"] and text.strip():
            if job["language"] == "en":
                result.translated_segments = segments
            else:
                translated = self._post(prefix + "/translations", key,
                                        {"model": translation_model, "response_format": "verbose_json"},
                                        audio, "The OpenAI-compatible translation service")
                result.translated_segments = _cues(translated.get("segments") or []) or [
                    Cue(0, duration, str(translated["text"])),
                ]
        return result

    def _sarvam(self, job: dict, audio: bytes, duration: float) -> Result:
        url = "https://api.sarvam.ai/speech-to-text"
        key = {"api-subscription-key": self.config.sarvam_key}
        language = {"auto": "unknown", "hi": "hi-IN", "hinglish": "hi-IN", "en": "en-IN"}[job["language"]]
        mode = "codemix" if job["language"] == "hinglish" else "transcribe"
        data = {"model": self.config.sarvam_model, "language_code": language, "mode": mode,
                "input_audio_codec": "wav"}
        if self.config.sarvam_model == "saaras:v4":
            data["timestamp_granularity"] = "segment"
        payload = self._post(url, key, data, audio, "Sarvam")
        text = str(payload["transcript"])
        segments = _cues(payload.get("segments") or []) or ([Cue(0, duration, text)] if text.strip() else [])
        detected = (payload.get("language_code") or language).split("-")[0]
        result = Result(detected if detected != "unknown" else None, segments=segments)
        if job["translate"] and text.strip():
            if detected == "en":
                result.translated_segments = segments
            else:
                data.pop("timestamp_granularity", None)
                translated = self._post(url, key, data | {"mode": "translate"}, audio, "Sarvam translation")
                result.translated_segments = [Cue(0, duration, str(translated["transcript"]))]
        return result
