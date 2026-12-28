"""How often a small Whisper model tells English from Hindi or Hinglish. python langid.py DATA MODEL_DIR [SECONDS]

Takes clips from every group in turn and stops at the time limit, so a short run is still balanced."""
import json
import sys
import time
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

import soundfile as sf
from faster_whisper import WhisperModel

root, folder = Path(sys.argv[1]), sys.argv[2]
limit = float(sys.argv[3]) if len(sys.argv) > 3 else 1e9
model = WhisperModel(folder, device='cpu', cpu_threads=1, compute_type='int8')
tally, spent = defaultdict(lambda: [0, 0]), []
wrong = []
groups = defaultdict(list)
for row in json.loads((root / 'manifest.json').read_text()):
    if row['group'] in ('en', 'hi', 'hinglish'):
        groups[row['group'], row['kind']].append(row)
rows = [row for turn in zip_longest(*groups.values()) for row in turn if row]
began = time.perf_counter()
for row in rows:
    if time.perf_counter() - began > limit:
        break
    samples, _ = sf.read(next((root / 'audio').glob(row['name'] + '.*')), dtype='float32')
    start = time.perf_counter()
    _, _, scores = model.detect_language(samples[:16000 * 30])
    spent.append(time.perf_counter() - start)
    scores = dict(scores)
    # Whisper often labels spoken Hindi as Urdu, and only English needs the other model.
    english = scores['en'] > scores['hi'] + scores['ur']
    right = english == (row['group'] == 'en')
    cell = tally[row['group'], row['kind']]
    cell[0] += right
    cell[1] += 1
    if not right:
        wrong.append((row['name'], round(scores['en'], 2), round(scores['hi'] + scores['ur'], 2)))
print(Path(folder).name, {'/'.join(k): f'{a}/{b}' for k, (a, b) in sorted(tally.items())},
      f'median {sorted(spent)[len(spent) // 2]:.2f} s')
print(wrong[:6])
