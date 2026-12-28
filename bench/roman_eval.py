"""Exact spelling evaluation. Never apply the recognition scorer's substitutions."""
import argparse
import json
import random
import re
import resource
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from roman import DEV, Renderer, canonical


def sample(rows):
    rng = random.Random(561228)
    keys = []
    for group, kind, size in [('hi', 'clean', 10), ('hi', 'monsoon', 10),
                              ('hinglish', 'clean', 34), ('hinglish', 'support', 6)]:
        pool = [r['name'] for r in rows if r['group'] == group and r['kind'] == kind]
        keys.extend(rng.sample(pool, size))
    return keys


def tokens(text):
    return re.findall(DEV.pattern + '|[a-z]+|[0-9]+', canonical(text.lower()))


def references(root):
    hindi = defaultdict(Counter)
    data = root / 'dakshina_dataset_v1.0/hi'
    for path in [*sorted((data / 'lexicons').glob('*.tsv')),
                 data / 'romanized/hi.romanized.rejoined.aligned.cased_nopunct.tsv']:
        with path.open() as stream:
            for row in stream:
                fields = row.rstrip().split('\t')
                if len(fields) < 2:
                    continue
                native, text = canonical(fields[0]), fields[1].lower()
                if DEV.fullmatch(native) and re.fullmatch('[a-z]+', text):
                    hindi[native][text] += int(fields[2]) if len(fields) == 3 else 1
    labels = {}
    for line in Path('loan-labels.txt').read_text().splitlines():
        spelling, *forms = line.split()
        for form in forms:
            labels[canonical(form)] = set(spelling.split('/'))
    return hindi, labels


def alignment(slots, prediction):
    """Minimum-edit alignment to public spelling variants, for direct ASR only."""
    m, n = len(slots), len(prediction)
    cost = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m + 1):
        for j in range(n + 1):
            if not i or not j:
                cost[i][j] = i + j
            else:
                mismatch = prediction[j-1] not in slots[i-1]
                cost[i][j] = min(cost[i-1][j-1] + mismatch, 1 + cost[i-1][j], 1 + cost[i][j-1])
    aligned = [''] * m
    while m and n:
        penalty = prediction[n-1] not in slots[m-1]
        if cost[m][n] == cost[m-1][n-1] + penalty:
            aligned[m-1] = prediction[n-1]
            m -= 1
            n -= 1
        elif cost[m][n] == cost[m-1][n] + 1:
            m -= 1
        else:
            n -= 1
    return aligned


def read(path):
    return json.loads(path.read_text())


def timed_render(method, folder, texts):
    start = time.perf_counter()
    render = Renderer(folder, method)
    load = time.perf_counter() - start
    count = sum(len(tokens(text)) for text in texts)
    runs = []
    for _ in range(6):
        start = time.perf_counter()
        output = [render(text) for text in texts]
        runs.append((time.perf_counter() - start) * 100 / count)
    return dict(load_s=load, first_s_per_100=runs[0], cached_s_per_100=statistics.median(runs[1:]),
                peak_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                tokens=count, unique=render.word.cache_info().currsize), output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('method', choices=['baseline', 'rules', 'xlit', 'hybrid', 'swift', 'apex', 'prime'])
    parser.add_argument('--qwen', default='gpu3.json')
    parser.add_argument('--whisper', nargs='+', default=['gpu1.json', 'gpu4.json'])
    args = parser.parse_args()
    root = args.root
    method = args.method
    keys = sample(read(root / 'manifest.json'))
    source = read(root / args.qwen)['cuda-qwen17-1']['rows']
    texts = [source[k]['text'] for k in keys]
    direct = method in ('swift', 'apex', 'prime')
    if direct:
        if method == 'swift':
            data = read(root / 'cpu-hi-swift-1.json')
            rows = data['rows']
        else:
            rows = {}
            for file in args.whisper:
                data = read(root / file)['cuda-hi-' + method + '-1']
                rows.update(data['rows'])
        output = [rows[k]['text'] for k in keys]
        total = sum(len(tokens(s)) for s in output)
        metrics = dict(peak_mib=data['peak_mib'], tokens=total, load_s=data['load'],
                       first_s_per_100=sum(rows[k]['elapsed'] for k in keys) * 100 / total)
    else:
        metrics, output = timed_render(method, root / 'roman', texts)
    hindi, loans = references(root / 'roman')
    counts = defaultdict(Counter)
    freq = Counter(w for text in texts for w in tokens(text))
    examples = {}
    for key, text, pred in zip(keys, texts, output, strict=True):
        words = tokens(text)
        slots = [loans.get(w) or set(hindi[w]) or {w} for w in words]
        got = tokens(pred)
        # A renderer that leaves a letter such as ऑ behind splits its word, so align it like direct output.
        if direct or len(got) != len(words):
            got = alignment(slots, got)
        assert len(words) == len(got), (key, len(words), len(got))
        for w, token, slot in zip(words, got, slots, strict=True):
            if w in loans:
                group = 'loans'
            elif w in hindi and hindi[w] and freq[w] >= 2:
                group = 'frequent'
            elif re.fullmatch('[a-z]+', w):
                group = 'latin'
            else:
                continue
            counts[group]['n'] += 1
            counts[group]['match'] += int(token in slot)
        examples[key] = pred
    metrics.update(scores=counts)
    (root / 'roman' / (method + '.json')).write_text(json.dumps(
        dict(metrics=metrics, outputs=examples), ensure_ascii=False, indent=2))
    print(method, json.dumps(metrics), flush=True)


if __name__ == '__main__':
    main()
