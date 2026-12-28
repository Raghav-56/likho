"""Build likho/data from public word lists, and measure the result on sentences kept out of the build.

python roman_data.py DATA           score on the held-out half of the Dakshina sentences
python roman_data.py DATA --write   write likho/data from all of them
"""
import json
import re
import sys
from collections import Counter, defaultdict
from itertools import islice
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from likho import roman as product  # noqa: E402

HINDI = re.compile(r'[\u0900-\u0963\u0971-\u097f]+')
HEADERS = {
    'hindi.tsv': '# Hindi words as people typed them. Derived from the Dakshina dataset v1.0 (Google Research), CC BY-SA 4.0.',
    'loans.tsv': '# English words written in Devanagari. Derived from the IndicXlit word lists (AI4Bharat, FlowMind), MIT.',
}


def sentences(root):
    pairs = []
    path = root / 'dakshina_dataset_v1.0/hi/romanized/hi.romanized.rejoined.aligned.cased_nopunct.tsv'
    for line in path.read_text().splitlines():
        native, _, typed = line.partition('\t')
        native, typed = product.canonical(native), typed.lower()
        if HINDI.fullmatch(native) and re.fullmatch('[a-z]+', typed):
            pairs.append((native, typed))
    return pairs


def typed_forms(root, pairs, lexicons):
    votes = defaultdict(Counter)
    for name in lexicons:
        path = root / f'dakshina_dataset_v1.0/hi/lexicons/hi.translit.sampled.{name}.tsv'
        for line in path.read_text().splitlines():
            native, typed, count = line.split('\t')
            if HINDI.fullmatch(native) and re.fullmatch('[a-z]+', typed):
                votes[product.canonical(native)][typed] += int(count)
    for native, typed in pairs:
        votes[native][typed] += 1
    # Ties go to the spelling nearest the rule, then alphabetically, so a rebuild gives the same file.
    out = {}
    for native, forms in votes.items():
        rule = product.spell(native)
        out[native] = min(forms, key=lambda form: (-forms[form], form != rule, form))
    return out


def loans(root):
    with (root / 'hi.tsv').open() as stream:
        common = {product.canonical(line.split('\t')[0]) for line in islice(stream, 700)}
    out = {}
    for line in (root / 'hi-english.tsv').read_text().splitlines():
        native, entries = line.split('\t')
        native = product.canonical(native)
        english, rank = min((entry.rsplit(':', 1) for entry in entries.split('|')), key=lambda item: int(item[1]))
        if native not in common and len(native) >= 3 and len(english) >= 3 and int(rank) <= 2 and english.isascii():
            out[native] = english
    return out


def main():
    root = Path(sys.argv[1]) / 'roman'
    pairs = sentences(root)
    english = loans(root)
    if '--write' in sys.argv:
        typed = typed_forms(root, pairs, ('train', 'dev', 'test'))
        typed = {k: v for k, v in typed.items() if v != english.get(k, product.spell(k))}
        product.DATA.mkdir(exist_ok=True)
        for name, table in (('hindi.tsv', typed), ('loans.tsv', english)):
            rows = [HEADERS[name], *('\t'.join(item) for item in sorted(table.items()))]
            (product.DATA / name).write_text('\n'.join(rows) + '\n')
            print(name, len(table))
        return
    half = len(pairs) // 2
    typed = typed_forms(root, pairs[:half], ('train',))
    from roman import ascii_hindi, borrowed
    old = borrowed(root)
    methods = {
        'Existing IAST': lambda w: ascii_hindi(w),
        'Schwa rules + loans': lambda w: old.get(w) or ascii_hindi(w, True),
        'New rules': product.spell,
        'New rules + loans': lambda w: english.get(w) or product.spell(w),
        'New rules + loans + typed forms': lambda w: typed.get(w) or english.get(w) or product.spell(w),
    }
    test = Counter(pairs[half:])
    total = test.total()
    labels = [line.split() for line in (REPO / 'bench/loan-labels.txt').read_text().splitlines()]
    result = {'heldout_words': total, 'unseen_words': sum(c for (n, _), c in test.items() if n not in typed)}
    for name, method in methods.items():
        done = {n: method(n).lower() for n in {n for n, _ in test}}
        match = sum(c for (n, t), c in test.items() if done[n] == t)
        unseen = sum(c for (n, t), c in test.items() if n not in typed and done[n] == t)
        forms = [(product.canonical(f), set(s.split('/'))) for s, *fs in labels for f in fs]
        loan = sum(method(f) in s for f, s in forms)
        result[name] = dict(typed_the_same=round(100 * match / total, 1),
                            unseen=round(100 * unseen / result['unseen_words'], 1),
                            loan_labels=f'{loan}/{len(forms)}')
        print(f'{name:34}', result[name])
    print(json.dumps({k: result[k] for k in ('heldout_words', 'unseen_words')}))


if __name__ == '__main__':
    main()
