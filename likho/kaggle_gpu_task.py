"""Workload uploaded to one private Kaggle session."""

import json
import os
import subprocess
import sys
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import groupby
from pathlib import Path
from queue import SimpleQueue

MANIFEST = Path("likho-manifest.json")
RESULTS = Path("likho-results.json")


def install(packages, *, target=None, timeout=240):
    command = [sys.executable, "-m", "pip", "install", "-q"]
    if target:
        command.extend(("--target", str(target)))
    subprocess.run(command + packages, check=True, timeout=timeout)


def bootstrap():
    manifest = json.loads(MANIFEST.read_text())
    runtimes = {item["runtime"] for item in manifest["tasks"]}
    install(["faster-whisper==1.2.1", "ctranslate2==4.9.5"])
    base = os.environ | {"OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
    if "qwen" in runtimes:
        install(["transformers==5.27.1"])
        subprocess.run([sys.executable, "likho_gpu_task.py", "--likho-infer", "qwen"], env=base, check=True)
    if "faster-whisper" in runtimes:
        # The T4 image has CUDA 13 tooling. CTranslate2 4.9.5 requires CUDA 12 and cuDNN 9.
        libs = Path("likho-cuda-libs").resolve()
        install(["nvidia-cublas-cu12==12.9.1.4", "nvidia-cudnn-cu12==9.10.2.21",
                 "nvidia-cuda-runtime-cu12==12.9.79"], target=libs)
        paths = [str(path) for path in libs.glob("nvidia/*/lib")]
        env = base | {"LD_LIBRARY_PATH": ":".join(paths + [os.environ.get("LD_LIBRARY_PATH", "")])}
        subprocess.run([sys.executable, "likho_gpu_task.py", "--likho-infer", "faster-whisper"], env=env, check=True)


class Qwen:
    def __init__(self, model_id, revision, device):
        import torch
        from transformers import AutoModelForMultimodalLM, AutoProcessor

        self.torch = torch
        self.processor = AutoProcessor.from_pretrained(model_id, revision=revision)
        self.network = AutoModelForMultimodalLM.from_pretrained(
            model_id, revision=revision, dtype=torch.float16, attn_implementation="eager",
        ).to(f"cuda:{device}").eval()

    def transcribe(self, samples, item):
        from likho_recognition import Cue, Result, speech_span

        span = speech_span(samples)
        if not span:
            return Result()
        start, end = span
        with self.torch.inference_mode():
            # Without this, Qwen guesses again for every window and can switch script inside one Note.
            inputs = self.processor.apply_transcription_request(audio=samples[start:end], language=item["language"])
            inputs = inputs.to(self.network.device, self.network.dtype)
            ids = self.network.generate(**inputs, max_new_tokens=256, do_sample=False)
            tokens = ids[:, inputs["input_ids"].shape[1]:]
            text = self.processor.decode(tokens, return_format="transcription_only")[0].strip()
        if not text:
            return Result(speech_detected=True)
        cue = Cue(start / 16000, end / 16000, text)
        language = "hi" if any("\u0900" <= char <= "\u097f" for char in text) else "en"
        return Result(language, segments=[cue], translated_segments=[cue] if item["translate"] else [],
                      speech_detected=True)


def infer(runtime):
    import ctranslate2
    import numpy as np
    from faster_whisper import WhisperModel
    from likho_recognition import transcribe_whisper

    manifest = json.loads(MANIFEST.read_text())
    results = (json.loads(RESULTS.read_text()) if RESULTS.exists() else
               {"batch_id": manifest["batch_id"], "results": {}, "errors": {}})
    if runtime == "qwen":
        import torch

        count = torch.cuda.device_count()
    else:
        count = ctranslate2.get_cuda_device_count()
    devices = list(range(min(2, count)))
    if not devices:
        raise RuntimeError("No Kaggle GPU was available.")

    def model_key(item):
        return item["model_id"], item["revision"], item["compute_type"]

    def save():
        temporary = RESULTS.with_suffix(".partial")
        temporary.write_text(json.dumps(results, ensure_ascii=False))
        temporary.replace(RESULTS)

    def transcribe(models, item):
        with zipfile.ZipFile(item["archive"]) as archive, archive.open(item["file"]) as raw, wave.open(raw) as wav:
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        model = models.get()
        try:
            if runtime == "qwen":
                return model.transcribe(samples, item).pack()
            return transcribe_whisper(
                model, samples, language=item["language"], beam_size=item["beam_size"],
                translate=item["translate"], initial_prompt=item["initial_prompt"],
            ).pack()
        finally:
            models.put(model)

    tasks = [item for item in manifest["tasks"] if item["runtime"] == runtime]
    for (model_id, revision, compute_type), group in groupby(sorted(tasks, key=model_key), model_key):
        items = list(group)
        active = devices[:len(items)]
        models = SimpleQueue()
        try:
            if runtime == "qwen":
                for device in active:
                    models.put(Qwen(model_id, revision, device))
            else:
                network = WhisperModel(model_id, revision=revision, device="cuda", device_index=active,
                                       compute_type=compute_type, cpu_threads=1, num_workers=len(active))
                for _ in active:
                    models.put(network)
                del network
        except Exception as exc:
            for item in items:
                results["errors"][item["id"]] = type(exc).__name__
            save()
            continue
        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            work = {pool.submit(transcribe, models, item): item["id"] for item in items}
            for future in as_completed(work):
                key = work[future]
                try:
                    results["results"][key] = future.result()
                except Exception as exc:
                    results["errors"][key] = type(exc).__name__
                save()
        del models


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[-2] == "--likho-infer":
        infer(sys.argv[-1])
    else:
        bootstrap()
