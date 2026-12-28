"""Add a speaker-diverse conversational check with spelling alternatives."""
import io
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq
import soundfile as sf


def build(root, group):
    field = "lattice" if group == "hi" else "text"
    columns = ['id', 'speaker_id', 'audio_length_s', field, 'audio']
    data = pq.read_table(root / ('monsoon.parquet' if group == 'hi' else 'men.parquet'), columns=columns, use_threads=False)
    indices = list(range(len(data)))
    random.Random(561228).shuffle(indices)
    speakers = set()
    manifest = root / 'manifest.json'
    rows = [r for r in json.loads(manifest.read_text()) if r['kind'] != 'monsoon' or r['group'] != group]
    for index in indices:
        item = data.slice(index, 1).to_pylist()[0]
        if item['speaker_id'] in speakers or not 3 <= item['audio_length_s'] <= 24:
            continue
        speakers.add(item['speaker_id'])
        key = item['id']
        name = f'{group}-monsoon-{key}'
        samples, rate = sf.read(io.BytesIO(item['audio']['bytes']))
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        if rate != 16000:
            from scipy.signal import resample_poly
            samples = resample_poly(samples, 16000, rate)
            rate = 16000
        sf.write(root / 'audio' / (name + '.flac'), samples, rate, subtype='PCM_16')
        row = dict(name=name, group=group, kind='monsoon', id=key, seconds=len(samples) / rate)
        if field == 'lattice':
            row.update(lattice=item['lattice'], text=' '.join(span[0] for span in item['lattice']))
        else:
            row.update(text=item['text'])
        rows.append(row)
        if len(speakers) == 32:
            break
    assert len(speakers) == 32
    manifest.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    for language in ("hi", "en"):
        build(Path(sys.argv[1]), language)
