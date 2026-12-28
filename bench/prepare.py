"""Build a fixed public test set in the supplied data directory."""
import csv
import io
import json
import random
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

ROOT = Path(sys.argv[1])
RATE = 16000
SEED = 561228
COUNT = 48
rng = random.Random(SEED)
noise = np.random.default_rng(SEED)
rows = []
audio = ROOT / 'audio'
audio.mkdir(exist_ok=True)


def read(raw):
    samples, rate = sf.read(io.BytesIO(raw), dtype='float32')
    assert samples.ndim == 1
    return resample_poly(samples, RATE, rate) if rate != RATE else samples


def save(group, kind, key, samples, text, parts=None):
    name = f'{group}-{kind}-{key}'
    sf.write(audio / (name + '.flac'), samples, RATE, subtype='PCM_16')
    rows.append(dict(name=name, group=group, kind=kind, id=key, seconds=len(samples) / RATE,
                     text=text, parts=parts))


def phone(samples):
    sigma = np.sqrt(np.mean(samples ** 2)) * 10 ** (-20 / 20)
    mixed = samples + noise.normal(0, sigma, len(samples))
    pcm = ['-f', 'f32le', '-ar', '16000', '-ac', '1']
    ff = ['ffmpeg', '-loglevel', 'error', '-threads', '1']
    encoded = subprocess.run(ff + pcm + ['-i', '-', '-c:a', 'libopus', '-b:a', '16k',
                                        '-application', 'voip', '-f', 'ogg', '-'],
                             input=mixed.astype('<f4').tobytes(), capture_output=True, check=True)
    decoded = subprocess.run(ff + ['-i', '-'] + pcm + ['-'], input=encoded.stdout,
                             capture_output=True, check=True)
    return np.frombuffer(decoded.stdout, dtype='<f4')[:len(samples)]


def group_clips(group, clips):
    for key, samples, text in clips:
        save(group, 'clean', key, samples, text)
        save(group, 'phone', key, phone(samples), text)
    parts, combined, refs = [], [], []
    for key, _, text in clips:
        parts.append(key)
        refs.append(text)
        combined.extend([sf.read(audio / f'{group}-phone-{key}.flac')[0], np.zeros(8000)])
        if sum(map(len, combined)) >= RATE * {'en': 128, 'hi': 260, 'hinglish': 195}[group]:
            break
    save(group, 'joined', 'note', np.concatenate(combined), ' '.join(refs), parts)


def english():
    with zipfile.ZipFile(ROOT / 'cv.zip') as z:
        records = csv.DictReader(io.TextIOWrapper(z.open('data/test.tsv')), delimiter='\t',
                                 quoting=csv.QUOTE_NONE)
        valid = [r for r in records if r['accents'] == 'India and South Asia (India, Pakistan, Sri Lanka)']
        sample = rng.sample(valid, COUNT)
        print(len(valid), 'English candidates,', len({r['client_id'] for r in sample}), 'speakers sampled')
        return [(r['path'][:-4], read(z.read('data/clips/' + r['path'])), r['sentence']) for r in sample]


def hindi():
    with (ROOT / 'hi.tsv').open() as f:
        valid = list(csv.reader(f, delimiter='\t', quoting=csv.QUOTE_NONE))
    sample = rng.sample(valid, COUNT)
    names = {'test/' + r[1] for r in sample}
    with tarfile.open(ROOT / 'hi.tgz', 'r|gz') as t:
        data = {m.name: read(t.extractfile(m).read()) for m in t if m.name in names}
    return [(r[1][:-4], data['test/' + r[1]], r[2]) for r in sample]


def hinglish():
    with tarfile.open(ROOT / 'mucs.tgz', 'r|gz') as t:
        meta = {m.name.split('/')[-1]: t.extractfile(m).read().decode().splitlines()
                for m in t if m.name in ('test/transcripts/segments', 'test/transcripts/text')}
    texts = dict(line.split(maxsplit=1) for line in meta['text'] if len(line.split()) > 1)
    valid = [(k, src, int(float(a) * RATE), int(float(b) * RATE))
             for k, src, a, b in map(str.split, meta['segments'])
             if re.search('[a-zA-Z]', texts.get(k, '')) and re.search('[अ-ह]', texts[k])
             and 3 <= float(b) - float(a) <= 25]
    sample = rng.sample(valid, COUNT)
    data = {}
    with tarfile.open(ROOT / 'mucs.tgz', 'r|gz') as t:
        for m in t:
            wanted = [(k, a, b) for k, src, a, b in sample if m.name == f'test/{src}.wav']
            if wanted:
                samples = read(t.extractfile(m).read())
                for k, a, b in wanted:
                    data[k] = samples[a:b].copy()
    return [(k, data[k], texts[k]) for k, *_ in sample]


if __name__ == '__main__':
    for label, get in [('en', english), ('hi', hindi), ('hinglish', hinglish)]:
        group_clips(label, get())
    for duration in (5, 15, 35):
        save('none', 'silence', str(duration), np.zeros(duration * RATE), '')
        save('none', 'noise', str(duration), noise.normal(0, .012, duration * RATE), '')
    (ROOT / 'manifest.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    for group in ('en', 'hi', 'hinglish'):
        print(group, [r['seconds'] for r in rows if r['group'] == group and r['kind'] == 'joined'])
