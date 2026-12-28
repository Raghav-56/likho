"""Prepare an isolated CUDA 12 runtime for CT2 on the CUDA 13 Kaggle image."""
import os
import subprocess
import sys
from pathlib import Path


def install():
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'faster-whisper==1.2.1',
                    'ctranslate2==4.9.5'], check=True, timeout=180)
    libs = Path('libs').absolute()
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--target', str(libs),
                    'nvidia-cublas-cu12==12.9.1.4', 'nvidia-cudnn-cu12==9.10.2.21',
                    'nvidia-cuda-runtime-cu12==12.9.79'], check=True, timeout=240)
    paths = [str(p) for p in libs.glob('nvidia/*/lib')]
    os.environ['LD_LIBRARY_PATH'] = ':'.join(paths + [os.getenv('LD_LIBRARY_PATH', '')])
