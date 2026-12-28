"""Write Hindi in the Latin letters people type. Latin text already in a Transcript stays as it is."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("data")
WORD = re.compile(r"[\u0900-\u0963\u0971-\u097f]+")
CONSONANTS = dict(zip(
    "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
    "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split(), strict=True,
)) | {"क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f", "ऴ": "l", "ळ": "l", "ऩ": "n", "ऱ": "r"}
VOWELS = dict(zip("अआइईउऊऋएऐओऔऑऍऎऒ", "a aa i ee u oo ri e ai o au o a e o".split(), strict=True))
SIGNS = dict(zip("ािीुूृेैोौॉॅॆॊ", "aa i ee u oo ri e ai o au o a e o".split(), strict=True))
# Dakshina prefers "men" for this word, which reads as an English word in Hinglish.
PREFERRED = {"में": "mein", "ऐप": "app", "फॉर्मेटिंग": "formatting"}
DIGITS = str.maketrans("०१२३४५६७८९", "0123456789", "\u200c\u200d")
NUKTA, HALANT = "़", "्"


def canonical(word: str) -> str:
    return unicodedata.normalize("NFC", word)


def spell(word: str) -> str:
    """Spell one Hindi word by rule, for words that no list covers."""
    units = []  # [consonant or "", vowel], where the vowel "a" is unwritten and may be silent
    unwritten = []
    letters = list(canonical(word))
    for index, char in enumerate(letters):
        following = letters[index + 1] if index + 1 < len(letters) else ""
        if char in CONSONANTS:
            char = char + NUKTA if following == NUKTA else char
            units.append([CONSONANTS.get(char, CONSONANTS[char[0]]), "a"])
            unwritten.append(True)
        elif char in VOWELS:
            units.append(["", VOWELS[char]])
            unwritten.append(False)
        elif not units:
            continue
        elif char in SIGNS:
            units[-1][1], unwritten[-1] = SIGNS[char], False
        elif char == HALANT:
            units[-1][1], unwritten[-1] = "", False
        elif char in "ंँ":
            units[-1][1] += "n"
            unwritten[-1] = False
        elif char == "ः":
            units[-1][1] += "h"
            unwritten[-1] = False
    if not units:
        return ""
    last = len(units) - 1
    # A final unwritten vowel is silent, except after clusters such as mitra and anya.
    if last and unwritten[last] and not (units[last - 1][1] == "" and units[last][0] in ("y", "r", "v")):
        units[last][1] = ""
    for index in range(last - 1, 0, -1):
        if unwritten[index] and units[index - 1][1] and units[index + 1][0] and units[index + 1][1]:
            units[index][1] = ""
    if last and units[last][1] in ("aa", "ee"):
        units[last][1] = units[last][1][0].replace("e", "i")
    # People type "dabaen" and "logaut", not "dabaaen" and "logaaut".
    return re.sub(r"aa+(?=[euo])", "a", "".join(consonant + vowel for consonant, vowel in units))


@lru_cache(maxsize=1)
def spellings() -> dict[str, str]:
    known = {}
    for name in ("loans.tsv", "hindi.tsv"):
        with (DATA / name).open(encoding="utf-8") as lines:
            known.update(line.rstrip("\n").split("\t") for line in lines if not line.startswith("#"))
    return known | PREFERRED


def romanize(text: str) -> str:
    known = spellings()

    def convert(match: re.Match) -> str:
        word = canonical(match[0])
        return known.get(word) or spell(word)

    text = WORD.sub(convert, text.translate(DIGITS))
    return re.sub(r"\s*[।॥]", ".", text)
