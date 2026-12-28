"""Pack only prepared public speech clips in transfer-sized archives."""
import json
import sys
import zipfile
from pathlib import Path

root = Path(sys.argv[1])
rows = json.loads((root / 'manifest.json').read_text())
with Path('clips.tsv').open('w') as f:
    print('group', 'source_id', 'seconds', 'joined_order', sep='\t', file=f)
    for r in rows:
        if r['kind'] in ('support', 'monsoon'):
            print(r['group'], r['name'], r['seconds'], '', sep='\t', file=f)
        if r['kind'] != 'clean':
            continue
        parts = next(n['parts'] for n in rows if n['group'] == r['group'] and n['kind'] == 'joined')
        order = parts.index(r['id']) + 1 if r['id'] in parts else ''
        print(r['group'], r['id'], r['seconds'], order, sep='\t', file=f)
files = [root / 'audio' / (r['name'] + '.flac') for r in rows]
index = 0
while files:
    index += 1
    size = 0
    with zipfile.ZipFile(root / f'speech{index}.zip', 'w') as archive:
        while files and size + files[0].stat().st_size <= 6 * 1024 ** 2:
            path = files.pop(0)
            archive.write(path, 'audio/' + path.name)
            size = archive.fp.tell()
        if not size:
            raise ValueError('An individual clip exceeds the transfer size')
