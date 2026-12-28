"""Kaggle entry point. Each subprocess sees a single GPU."""
import json
import os
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cuda import install

for archive in sorted(Path('.').glob('speech*.zip')):
    with zipfile.ZipFile(archive) as z:
        z.extractall('.')
assert len(list(Path('audio').glob('*.flac'))) == len(json.loads(Path('manifest.json').read_text()))
models = json.loads(Path('models.json').read_text())
os.environ.update(OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='1', HF_HUB_DISABLE_PROGRESS_BARS='1')
jobs = json.loads(os.environ['JOBS'])
if Path('previous.json').exists():
    previous = json.loads(Path('previous.json').read_text())
    for group in jobs:
        for key, beam, *_ in group:
            stem = f'cuda-{key}-{beam}'
            if stem in previous:
                assert previous[stem]['model'] == models[key]
                Path(stem + '.json').write_text(json.dumps(previous[stem], ensure_ascii=False))
if all(models[key].get('runtime') == 'transformers' for group in jobs for key, *_ in group):
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'transformers==5.27.1',
                    'faster-whisper==1.2.1'], check=True, timeout=180)
else:
    install()
if any(key.startswith('hi-') for group in jobs for key, *_ in group):
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'transformers==4.57.3'],
                   check=True, timeout=180)


def worker(device):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(device))
    failed = []
    for key, beam, *options in jobs[device]:
        command = [sys.executable, 'run.py', '.', key, '--device', 'cuda', '--beam', str(beam)]
        if options:
            command.extend(['--supplement', *options])
        try:
            if key.startswith('hi-'):
                repo = models[key]
                dest = 'ct-' + key
                if not Path(dest).is_dir():
                    subprocess.run(['ct2-transformers-converter', '--model', repo['id'],
                                    '--revision', repo['revision'], '--output_dir', dest,
                                    '--quantization', 'float16', '--copy_files',
                                    'tokenizer.json', 'preprocessor_config.json'],
                                   env=env, timeout=540, check=True)
                command += ['--model-dir', dest]
            subprocess.run(command, env=env, timeout=2100, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            failed.append([key, beam])
    return failed


def checkpoint():
    obj = {p.stem: json.loads(p.read_text()) for p in Path('.').glob('cuda-*.json')}
    Path('progress.tmp').write_text(json.dumps(obj, ensure_ascii=False))
    Path('progress.tmp').replace('progress.json')


def usage():
    return subprocess.check_output(['nvidia-smi', '--query-gpu=memory.free,utilization.gpu',
                                    '--format=csv,noheader,nounits'], text=True).strip().splitlines()


info = usage()
assert len(info) == 2 and all(int(s.split(',')[0]) >= 9000 for s in info), info
with ThreadPoolExecutor(max_workers=2) as pool:
    futures = [pool.submit(worker, i) for i in range(2)]
    while not all(f.done() for f in futures):
        checkpoint()
        print('MiB free, % busy', usage(), flush=True)
        time.sleep(10)
    checkpoint()
    failures = [f.result() for f in futures]
    print('Failures', failures)
    assert not any(failures)
