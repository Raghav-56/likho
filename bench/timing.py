"""Stamp the first progress report per model on the submitting host."""
import json
import re
import sys
import time
from pathlib import Path

target = Path(sys.argv[1])
start = float(sys.argv[2])
events = {}
for line in sys.stdin:
    print(line, end='', flush=True)
    match = re.match(r'^([a-z0-9.-]+) (\d+) / (\d+) (\S+) (\d+\.\d+)', line)
    if match:
        key = match[1]
    elif line.startswith('Checkpoint saved:'):
        payload = json.loads(target.with_suffix('').read_text())
        for model, run in payload.items():
            if run['rows']:
                events.setdefault(model + '-received', {'seconds': round(time.monotonic() - start, 2)})
        key = 'last_checkpoint'
    elif line.startswith('Executing cell'):
        key = 'first_cell'
    elif line.startswith('Session ') and 'requested' in line:
        key = 'requested'
    else:
        continue
    if key not in events or key == 'last_checkpoint':
        events[key] = {'seconds': round(time.monotonic() - start, 2)}
        if match:
            events[key].update(clip=match[4], work_s=float(match[5]))
        target.write_text(json.dumps(events, indent=2))
