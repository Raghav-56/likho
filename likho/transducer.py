from __future__ import annotations

from pathlib import Path

import numpy as np

from .audio import RATE
from .config import Model
from .recognition import Cue, Result, speech_span

FILES = ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")


class Transducer:
    def __init__(self, spec: Model, threads: int):
        import sherpa_onnx
        from huggingface_hub import snapshot_download

        supplied = spec.path or snapshot_download(spec.id, revision=spec.revision, allow_patterns=FILES)
        root = Path(supplied)
        self.streaming = spec.runtime == "sherpa-streaming"
        recognizer = sherpa_onnx.OnlineRecognizer if self.streaming else sherpa_onnx.OfflineRecognizer
        self.recognizer = recognizer.from_transducer(
            tokens=str(root / FILES[0]), encoder=str(root / FILES[1]),
            decoder=str(root / FILES[2]), joiner=str(root / FILES[3]),
            num_threads=threads, model_type="nemo_transducer", decoding_method="greedy_search",
        )

    def transcribe(self, samples, *, language: str | None, translate: bool, **options) -> Result:
        span = speech_span(samples)
        if not span:
            return Result()
        start, end = span
        network = self.recognizer
        stream = network.create_stream()
        if self.streaming:
            stream.set_option("language", language or "auto")
        stream.accept_waveform(RATE, samples[start:end])
        if self.streaming:
            stream.accept_waveform(RATE, np.zeros(2 * RATE, dtype=np.float32))
            stream.input_finished()
            while network.is_ready(stream):
                network.decode_stream(stream)
            text = network.get_result(stream).strip()
        else:
            network.decode_stream(stream)
            text = stream.result.text.strip()
        result = Result(language, speech_detected=True)
        if text:
            result.segments = [Cue(start / RATE, end / RATE, text)]
            if translate and language == "en":
                result.translated_segments = result.segments
        return result
