"""Make a small public batch to time a fresh GPU session without bulk uploads."""
import json
import sys
import zipfile
from pathlib import Path

root = Path(sys.argv[1])
source = json.loads((root / 'manifest.json').read_text())
batch = [next(x for x in source if x['group'] == group and x['kind'] == 'phone')
         for group in ('en', 'hi', 'hinglish')]
out = root / 'cold'
out.mkdir(exist_ok=True)
(out / 'manifest.json').write_text(json.dumps(batch, ensure_ascii=False))
with zipfile.ZipFile(out / 'speech1.zip', 'w') as archive:
    for row in batch:
        item = Path('audio') / (row['name'] + '.flac')
        archive.write(root / item, str(item))
