# 0009. Spell Roman Hindi from word lists, after recognition

Status: Accepted on 2026-12-29. Replaces an earlier version that chose the indic-transliteration package.

The recognisers we picked write Hinglish in Devanagari, English words included. When the requested Script is Roman, Likho spells each Hindi word after recognition. It looks in three places, in order: a list of Hindi words as people typed them, a list of English words written in Hindi letters, and then a small set of rules. Words already in Latin letters are left alone.

The recognised text and its timings are saved unchanged. Asking for the same Note in another Script therefore writes the saved text again and never repeats the recognition. If spelling fails, the Transcript is delivered in Hindi letters.

## Considered options

Scores are from `bench/roman_data.py` and `bench/roman_eval.py`. "Typed the same" is the share of 85,605 words, from sentences kept out of the lists, that match what one person typed. People differ, so 100% is not reachable.

| Method | Typed the same | English words spelled correctly |
| --- | --- | --- |
| indic-transliteration with fixed substitutions | 38.4% | 7 of 147 |
| Its rules with silent vowels removed, plus the English list | 45.2% | 128 of 147 |
| **Word lists, then our rules** | **72.0%** | **134 of 147** |

- **IndicXlit**, a neural speller, got 69% of common Hindi words right on a separate set of 60 recognised clips, against 90% for rules with the English list. It also adds a model to download.
- **Oriserve's Whisper models** write Roman text directly and spell well, but they make about two and a half times as many recognition errors as Qwen on whole notes (23.6% and 9.1%).

## Consequences

The two lists add 4 MB to the repository. The Hindi list comes from the Dakshina dataset and stays under CC BY-SA 4.0, apart from the MIT code. The English list is MIT. Rare names fall back to the rules and can look odd. Correct one by adding it to `PREFERRED` in `likho/roman.py`.
