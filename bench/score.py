"""Micro-averaged edit rates with a paired, clip-level bootstrap."""
import argparse
import json
import re
import unicodedata
from functools import cache
from pathlib import Path

import numpy as np
from rapidfuzz.distance import Levenshtein
from uroman import Uroman


def normalize(text):
    chars = []
    for ch in unicodedata.normalize('NFKC', text).casefold():
        if ch in "'’" or unicodedata.category(ch) == 'Cf':
            continue
        if ch.isdecimal():
            chars.append(str(unicodedata.decimal(ch)))
        elif unicodedata.category(ch)[0] in 'LMN':
            chars.append(ch)
        else:
            chars.append(' ')
    return ' '.join(''.join(chars).split())


@cache
def romanizer():
    return Uroman()


@cache
def spellings():
    aliases = {}
    for line in Path(__file__).with_name('spellings.txt').read_text().splitlines():
        key, *variants = line.split()
        for variant in variants:
            aliases[normalize(variant)] = key
    return aliases


@cache
def latin(word):
    word = spellings().get(word, word)
    if not word.isascii():
        word = normalize(romanizer().romanize_string(word, lcode='hin'))
    word = re.sub(r'([a-z])\1+', r'\1', word)
    if word == 'mein':
        return 'men'
    return re.sub(r'(?<=[aeiou])m(?=$|[dtkg])', 'n', word)


def roman(text):
    return ' '.join(latin(w) for w in normalize(text).split())


def repeats(text):
    words = normalize(text).split()
    for width in range(1, 9):
        for start in range(len(words) - 4 * width + 1):
            unit = words[start:start + width]
            if words[start:start + 4 * width] == unit * 4:
                return True
    return False


def edits(ref, hyp):
    a, b = ref.split(), hyp.split()
    x, y = ''.join(a), ''.join(b)
    return [Levenshtein.distance(a, b), len(a), Levenshtein.distance(x, y), len(x)]


def summarize(values):
    values = np.array(values)
    sample = np.random.default_rng(561228).integers(len(values), size=(2000, len(values)))
    totals = values.sum(axis=0)
    boots = values[sample].sum(axis=1)
    def interval(i):
        rates = 100 * boots[:, i] / boots[:, i + 1]
        return [round(float(n), 2) for n in (100 * totals[i] / totals[i + 1],
                                             *np.quantile(rates, [.025, .975]))]
    return dict(**({'oiwer': interval(10)} if len(totals) == 12 else {}),
                n=len(values), wer=interval(0), cer=interval(2),
                roman_wer=interval(4), roman_cer=interval(6),
                rtf=round(float(totals[8] / totals[9]), 4))


def score(rows, run):
    out = {k: run[k] for k in ['model', 'device', 'beam', 'load', 'peak_mib']}
    predictions = run['rows']
    out['controls'] = {}
    out['repeated'] = []
    out['empty'] = []
    for group in run['model']['groups'] + ['none']:
        subsets = {}
        for row in rows:
            if row['group'] != group or row['name'] not in predictions:
                continue
            pred = predictions[row['name']]
            hyp = normalize(pred['text'])
            if group == 'none':
                out['controls'][row['name']] = len(hyp.split())
                continue
            ref = normalize(row['text'])
            if not hyp:
                out['empty'].append(row['name'])
            if repeats(hyp) and not repeats(ref):
                out['repeated'].append(row['name'])
            values = edits(ref, hyp) + edits(roman(ref), roman(hyp)) + [pred['elapsed'], row['seconds']]
            if 'lattice' in row:
                from voi_oiwer import oiwer
                alignment = oiwer(pred['text'], row['lattice'], 'hindi')
                values.extend([sum(alignment[4]), alignment[5]])
            if row['kind'] == 'joined':
                a, b = roman(ref).split()[-12:], roman(hyp).split()[-12:]
                subsets['joined'] = dict(wer=round(100 * values[0] / values[1], 2),
                                         roman_wer=round(100 * values[4] / values[5], 2),
                                         last12_edits=Levenshtein.distance(a, b),
                                         seconds=row['seconds'], chunks=pred['chunks'],
                                         rtf=round(pred['elapsed'] / row['seconds'], 4))
            else:
                subsets.setdefault(row['kind'], []).append(values)
        if subsets:
            out[group] = {k: v if k == 'joined' else summarize(v) for k, v in subsets.items()}
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('files', type=Path, nargs='+')
    args = parser.parse_args()
    rows = json.loads((args.root / 'manifest.json').read_text())
    merged = {}
    for path in args.files:
        contents = json.loads(path.read_text())
        runs = {path.stem: contents} if 'rows' in contents else contents
        for key, run in runs.items():
            if key in merged:
                previous = merged[key]
                if previous['model'] != run['model'] or previous['rows'].keys() & run['rows'].keys():
                    raise ValueError(f'{key}: inconsistent model or overlapping clips')
                previous['rows'].update(run['rows'])
                previous['peak_mib'] = max(run['peak_mib'], previous['peak_mib'])
            else:
                merged[key] = run
    results = {}
    for key, run in merged.items():
        groups = run['model']['groups'] + ['none']
        required = {r['name'] for r in rows if r['group'] in groups}
        if set(run['rows']) != required:
            raise ValueError(f'{key} incomplete: {len(run["rows"])} of {len(required)} items')
        results[key] = score(rows, run)
    print(json.dumps(results, ensure_ascii=False, indent=2))
