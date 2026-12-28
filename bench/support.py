"""Independent whole recordings for a check on MUCS segment-boundary errors."""
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import numpy as np
import requests
import soundfile as sf

SOURCES = [
    ('airline-customersupport-Hinglish-audio', '40f4be72c8cf2890ec88796919fe3bb42452553a',
     'मेरी flight delay हो गई next flight में seat book कर सकते हैं मैं airport पर फंसा हूँ और जल्दी destination पहुँचना चाहता हूँ'),
    ('banking-customersupport-hinglish-audio', 'f5d91a3eba60b4485074eaa0126925d338c9d74b',
     'मेरा online banking password भूल गया कैसे reset करूँ मेरा account lock हो गया है और मुझे जल्दी bill pay करना है please guide करें'),
    ('e-commerce-customersupport-hinglish-audio', '0a2ee32b1ea7d6a04b39d350bd1510e842889320',
     'मेरा order अभी तक नहीं आया उसका tracking कर सकते हैं कल तक आना था मुझे लगता है कहीं खो गया please update दें'),
]


def build(root):
    rng = random.Random(561228)
    directory = root / 'audio'
    directory.mkdir(parents=True, exist_ok=True)
    rows = []
    for repo, commit, text in SOURCES:
        url = 'https://huggingface.co/api/datasets/HumynLabs/' + repo + '/revision/' + commit
        meta = requests.get(url, timeout=20)
        meta.raise_for_status()
        files = sorted(r['rfilename'] for r in meta.json()['siblings'] if r['rfilename'].endswith('.wav'))
        for filename in rng.sample(files, 8):
            key = hashlib.sha256(filename.encode()).hexdigest()[:16]
            name = f'hinglish-support-{repo.split("-")[0]}-{key}'
            url = f'https://huggingface.co/datasets/HumynLabs/{repo}/resolve/{commit}/{quote(filename)}'
            response = requests.get(url, timeout=40)
            response.raise_for_status()
            result = subprocess.run(['ffmpeg', '-loglevel', 'error', '-threads', '1', '-i', '-',
                                     '-f', 'f32le', '-ac', '1', '-ar', '16000', '-'],
                                    input=response.content, capture_output=True, check=True)
            data = np.frombuffer(result.stdout, dtype='<f4')
            sf.write(directory / (name + '.flac'), data, 16000, subtype='PCM_16')
            rows.append(dict(name=name, group='hinglish', kind='support', id=key,
                             seconds=len(data) / 16000, text=text))
            print(name, len(data) / 16000, flush=True)
    manifest = root / 'manifest.json'
    original = json.loads(manifest.read_text())
    combined = [r for r in original if r['kind'] != 'support'] + rows
    manifest.write_text(json.dumps(combined, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    build(Path(sys.argv[1]))
