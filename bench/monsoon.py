"""Add a speaker-diverse conversational Hindi check with spelling alternatives."""
import io
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq
import soundfile as sf


def build(root):
    columns = ['id', 'speaker_id', 'audio_length_s', 'lattice', 'audio']
    data = pq.read_table(root / 'monsoon.parquet', columns=columns, use_threads=False)
    indices = list(range(len(data)))
    random.Random(561228).shuffle(indices)
    speakers = set()
    manifest = root / 'manifest.json'
    rows = [r for r in json.loads(manifest.read_text()) if r['kind'] != 'monsoon']
    for index in indices:
        item = data.slice(index, 1).to_pylist()[0]
        if item['speaker_id'] in speakers or not 3 <= item['audio_length_s'] <= 24:
            continue
        speakers.add(item['speaker_id'])
        key = item['id']
        name = f'hi-monsoon-{key}'
        samples, rate = sf.read(io.BytesIO(item['audio']['bytes']))
        assert rate == 16000 and samples.ndim == 1
        sf.write(root / 'audio' / (name + '.flac'), samples, rate, subtype='PCM_16')
        rows.append(dict(name=name, group='hi', kind='monsoon', id=key,
                         seconds=len(samples) / rate, lattice=item['lattice'],
                         text=' '.join(span[0] for span in item['lattice'])))
        if len(speakers) == 32:
            break
    assert len(speakers) == 32
    manifest.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    build(Path(sys.argv[1]))
