# 0009. Render Roman Hindi after recognition

A Hinglish Note can mix Hindi with English names, URLs and product terms. Prefer a recogniser that can write Hindi in Devanagari, then use indic-transliteration on Devanagari spans alone when the requested Script is Roman. Keep the recogniser's Latin words and timings intact.

## Considered options

Oriserve produces Roman text directly, but it would require guessing which Latin words to convert for Devanagari. IndicXlit can rank spellings for a word, but cannot tell whether an isolated Latin word is Hindi or English. The [benchmark](../../bench/README.md) uses a separate spelling list for scoring only.

## Consequences

A mechanical Roman spelling can differ from a person's usual spelling. Report the actual Script of the Transcript. When Hindi comes back in Latin letters and the user requested Devanagari, prefer a Hindi-directed retry over converting every Latin word.
