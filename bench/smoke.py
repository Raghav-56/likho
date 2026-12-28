"""Run on a fresh two-T4 notebook with one public English example."""
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

print(len(list(Path('/kaggle/input').glob('*'))), 'mounted inputs',
      len(os.sched_getaffinity(0)), 'CPUs', shutil.disk_usage('.').free, 'free bytes')
subprocess.run(['nvidia-smi', '--query-gpu=name,memory.free,memory.total', '--format=csv'], check=True)
from cuda import install
install()
subprocess.run([sys.executable, '-c', '''
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from faster_whisper import WhisperModel
import soundfile as sf
import numpy as np
from scipy.signal import resample_poly

audio, rate = sf.read('sample.mp3', dtype='float32')
audio = resample_poly(audio, 16000, rate).astype(np.float32)
from huggingface_hub import snapshot_download

model = json.loads(Path('picks.json').read_text())['models']['tiny.en']
path = snapshot_download(model['id'], revision=model['revision'])


def run(device):
    net = WhisperModel(path, device='cuda', device_index=device, compute_type='float16')
    segments, _ = net.transcribe(audio, beam_size=1, language='en', vad_filter=True,
                                 temperature=0, condition_on_previous_text=False)
    return ''.join(s.text for s in segments)


with ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(run, [0, 1]))
Path('smoke.json').write_text(json.dumps(dict(model=model, results=results)))
assert results[0].strip() and results[0] == results[1]
'''], check=True, timeout=120)
