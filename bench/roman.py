"""Render Devanagari words and leave pre-existing Latin text untouched."""
import functools
import re
import unicodedata
from itertools import islice
from pathlib import Path

DEV = re.compile(r'[अ-हक़-य़][\u0900-\u0963\u0971-\u097f]*')


def canonical(word):
    return unicodedata.normalize('NFC', word)


def ascii_hindi(word, schwa=False):
    """Reproduce Likho's initial IAST renderer. Optionally drop internal schwas."""
    from indic_transliteration import sanscript

    if schwa:
        letters = list(word)
        vowel_ahead = False
        for i in reversed(range(1, len(letters))):
            c = letters[i]
            if c in 'ंँः':
                continue
            if not 'क' <= c <= 'ह':
                vowel_ahead = c != '्'
                continue
            after = letters[i+1] if i + 1 < len(letters) else ''
            if after and ('ा' <= after <= '्' or after in '़ंँः'):
                continue
            if vowel_ahead and letters[i-1] != '्':
                letters[i] += '्'
                vowel_ahead = False
            else:
                vowel_ahead = i < len(letters)-1
        word = ''.join(letters)
    output = sanscript.transliterate(word, sanscript.DEVANAGARI, sanscript.IAST)
    output = output.translate(str.maketrans({'ā': 'aa', 'ī': 'ee', 'ū': 'oo', 'ś': 'sh', 'ṣ': 'sh'}))
    output = output.replace('ṃ', 'n').replace('ṁ', 'n').replace('~', 'n')
    output = re.sub(r'([bcdfghjklmnpqrstvwxyzṅñṭḍṇṛḷ])a\b', r'\1', output)
    return ''.join(c for c in unicodedata.normalize('NFKD', output) if not unicodedata.combining(c))


def borrowed(root):
    with (root / 'hi.tsv').open() as stream:
        protected = {canonical(s.split('\t')[0]) for s in islice(stream, 700)}
    out = {}
    with (root / 'hi-english.tsv').open() as stream:
        for line in stream:
            native, entries = line.strip().split('\t')
            native = canonical(native)
            if native in protected or len(native) < 3:
                continue
            variants = [entry.rsplit(':', 1) for entry in entries.split('|')]
            english, rank = min(variants, key=lambda item: int(item[1]))
            if len(english) >= 3 and int(rank) <= 2:
                out[native] = english
    return out


class IndicXlit:
    """AI4Bharat IndicXlit, greedy decoding of wasi-master's public int8 export."""

    def __init__(self, root):
        import onnxruntime as ort

        config = ort.SessionOptions()
        config.intra_op_num_threads = config.inter_op_num_threads = 1
        def session(component):
            path = root / f'indicxlit-latin-{component}.int8.onnx'
            return ort.InferenceSession(str(path), config, providers=['CPUExecutionProvider'])

        self.encoder = session('encoder')
        self.decoder = session('decoder')
        vocab = (root / 'indicxlit-latin-vocab.txt').read_text().splitlines()
        self.chars = {s: i for i, s in enumerate(x[2:] for x in vocab if x.startswith('s\t'))}
        self.alphabet = [x[2:] for x in vocab if x.startswith('t\t')]
        self.choices = [i for i, c in enumerate(self.alphabet) if re.fullmatch('[a-z]', c)]

    def __call__(self, word):
        import numpy as np

        source = '__hi__', *word, '</s>'
        if len(word) > 64 or any(s not in self.chars for s in source):
            return ascii_hindi(word, True)
        src = np.array([[self.chars[c] for c in source]], dtype=np.int64)
        cross_k, cross_v = self.encoder.run(None, {'src': src})
        cache = np.empty((6, 1, 4, 0, 64), dtype=np.float32)
        token = self.alphabet.index('</s>')
        inputs = dict(self_k=cache, self_v=cache, cross_k=cross_k, cross_v=cross_v)
        result = []
        for i in range(len(word) * 2 + 6):
            inputs.update(token=np.array([[token]], dtype=np.int64), pos=np.array([i], dtype=np.int64))
            logits, inputs['self_k'], inputs['self_v'] = self.decoder.run(None, inputs)
            letters = self.choices if i == 0 else [2, *self.choices]
            token = letters[np.argmax(logits[0, letters])]
            if token == 2:
                return ''.join(result)
            result.append(self.alphabet[token])
        return ascii_hindi(word, True)


class Renderer:
    def __init__(self, root: Path, method: str):
        self.loans = borrowed(root) if method in ('rules', 'hybrid') else {}
        self.engine = IndicXlit(root) if method in ('xlit', 'hybrid') else None
        self.schwa = method != 'baseline'
        self.word = functools.lru_cache(maxsize=4096)(self.convert)

    def convert(self, word):
        if word in self.loans:
            return self.loans[word]
        if self.engine:
            return self.engine(word)
        return ascii_hindi(word, self.schwa)

    def __call__(self, text):
        return DEV.sub(lambda m: self.word(canonical(m[0])), text).replace('।', '.').replace('॥', '.')
