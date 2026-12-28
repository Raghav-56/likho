"""Collect separate ARM rendering trials and publish short attributed extracts."""
import json
import sys
from pathlib import Path

from roman_eval import sample

METHODS = {
    'baseline': 'Existing IAST',
    'rules': 'Schwa rules + loans',
    'xlit': 'IndicXlit',
    'hybrid': 'IndicXlit + loans',
    'swift': 'Oriserve Swift, ARM',
    'apex': 'Oriserve Apex, T4',
    'prime': 'Oriserve Prime, T4',
}


def percent(group):
    return f"{group['match']}/{group['n']} ({100 * group['match']/group['n']:.1f}%)"


def report(root):
    runs = {method: json.loads((root / 'roman' / (method + '.json')).read_text())
            for method in METHODS}
    ids = sample(json.loads((root / 'manifest.json').read_text()))
    results = {m: run['metrics'] for m, run in runs.items()}
    Path('roman-results.json').write_text(json.dumps(dict(ids=ids, methods=results), indent=2) + '\n')
    lines = ['| Method | Frequent Hindi | English loans | Existing Latin | First s/100 | Cached s/100 | RSS MiB |',
             '| --- | --- | --- | --- | --- | --- | --- |']
    for key, stats in results.items():
        counts = stats['scores']
        rates = ' | '.join(percent(counts[k]) for k in ['frequent', 'loans', 'latin'])
        warm = f"{stats['cached_s_per_100']:.5f}" if 'cached_s_per_100' in stats else 'n/a'
        lines.append(f"| {METHODS[key]} | {rates} | {stats['first_s_per_100']:.4f} | {warm} | {stats['peak_mib']:.0f} |")
    lines.extend(['', '### Public examples', '',
                  'The first eight words of each recognition, in source order. The direct recogniser can start elsewhere. The index is one-based in [roman-results.json](roman-results.json).', '',
                  '| # | Qwen source | IAST | Schwa + loans | IndicXlit | IndicXlit + loans | Oriserve Apex |',
                  '| --- | --- | --- | --- | --- | --- | --- |'])
    source = json.loads((root / 'gpu3.json').read_text())['cuda-qwen17-1']['rows']
    for index in (0, 1, 5, 8, 10, 12, 13, 17, 21, 27, 31, 35, 54, 56, 57):
        key = ids[index]
        texts = [source[key]['text']] + [runs[k]['outputs'][key] for k in
                                          ('baseline', 'rules', 'xlit', 'hybrid', 'apex')]
        lines.append(f'| {index+1} | ' + ' | '.join(' '.join(t.split()[:8]).replace('|', '\\|')
                                                  for t in texts) + ' |')
    print('\n'.join(lines))


if __name__ == '__main__':
    report(Path(sys.argv[1]))
