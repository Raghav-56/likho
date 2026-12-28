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


def bootstrap():
    # The T4 image has CUDA 13 tooling. CTranslate2 4.9.5 requires CUDA 12 and cuDNN 9.
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "faster-whisper==1.2.1", "ctranslate2==4.9.5"],
        check=True, timeout=180,
    )
    libs = Path("likho-cuda-libs").resolve()
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "--target", str(libs),
         "nvidia-cublas-cu12==12.9.1.4", "nvidia-cudnn-cu12==9.10.2.21", "nvidia-cuda-runtime-cu12==12.9.79"],
        check=True, timeout=240,
    )
    paths = [str(path) for path in libs.glob("nvidia/*/lib")]
    environment = os.environ | {
        "LD_LIBRARY_PATH": ":".join(paths + [os.environ.get("LD_LIBRARY_PATH", "")]),
        "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1",
    }
    subprocess.run([sys.executable, "likho_gpu_task.py", "--likho-infer"], env=environment, check=True)


def infer():
    import ctranslate2
    import numpy as np
    from faster_whisper import WhisperModel
    from likho_recognition import transcribe_whisper

    manifest = json.loads(Path("likho-manifest.json").read_text())
    results = {"batch_id": manifest["batch_id"], "results": {}, "errors": {}}
    devices = list(range(min(2, ctranslate2.get_cuda_device_count())))
    if not devices:
        raise RuntimeError("No Kaggle GPU was available.")

    def model_key(item):
        return item["model_id"], item["revision"], item["compute_type"]

    def transcribe(model, item):
        with zipfile.ZipFile(item["archive"]) as archive, archive.open(item["file"]) as raw, wave.open(raw) as wav:
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        return transcribe_whisper(
            model, samples, language=item["language"], beam_size=item["beam_size"],
            translate=item["translate"], initial_prompt=item["initial_prompt"],
        ).pack()

    def save():
        path = Path("likho-results.partial")
        path.write_text(json.dumps(results, ensure_ascii=False))
        path.replace("likho-results.json")

    for (model_id, revision, compute_type), group in groupby(sorted(manifest["tasks"], key=model_key), model_key):
        items = list(group)
        try:
            active = devices[:len(items)]
            model = WhisperModel(model_id, revision=revision, device="cuda", device_index=active,
                                 compute_type=compute_type, cpu_threads=1, num_workers=len(active))
        except Exception as exc:
            for item in items:
                results["errors"][item["id"]] = type(exc).__name__
            save()
            continue

        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            work = {pool.submit(transcribe, model, item): item["id"] for item in items}
            for future in as_completed(work):
                key = work[future]
                try:
                    results["results"][key] = future.result()
                except Exception as exc:
                    results["errors"][key] = type(exc).__name__
                save()
        del model


if __name__ == "__main__":
    if sys.argv[-1:] == ["--likho-infer"]:
        infer()
    else:
        bootstrap()
