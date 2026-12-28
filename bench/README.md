# Likho speech benchmarks

What Likho uses, and why. The settings are in [likho/models.toml](../likho/models.toml), exact revisions of everything tested in [models.json](models.json), and the [survey](research.md) covers licences and runtimes.

- **English, Quick: Parakeet TDT v3.** Fewest errors of the CPU models, and 14 times faster than the speech itself.
- **Hindi and Hinglish, Quick: Nemotron 3.5.** About half the errors of the next CPU model on conversation, at five times the speed of the speech.
- **Best: Qwen3-ASR 1.7B for every language.** Fewest errors on English and Hindi conversation and on whole Hinglish notes. One model also means one GPU session for a mixed batch.
- **Hinglish could change.** Shunya's Hinglish model did better on short noisy tutorial clips (40.0% against 50.9%, with overlapping intervals), but worse on whole notes (17.3% against 9.1%). Both sets are weak: the first has misaligned references and the second repeats three scripts. We need real Hinglish voice notes to settle it.
- **Better has no model of its own.** No slower CPU model beat Quick, so the app does not offer it.

## Reading the results

Error rates are percentages. Lower is better. A real-time factor (RTF) of 0.2 means 12 seconds to process a minute of speech after loading. Each measurement includes speech detection and decoding but excludes network transfers, file decoding, model loading and the GPU queue. We timed individual clips on a shared machine. These rates describe a warm worker, not a service-level guarantee.

We sorted each device by error on conversational speech or whole support recordings. The clean and phone columns use the same 48 source clips per language. The phone version combines noise with compression. The conversation and support columns use separate recordings. OIWER accepts alternate spellings supplied by the Hindi annotators. Tail edits count changes needed to match the last 12 reference words after Roman conversion. A high count can reflect wrong words as well as missing audio.

<!-- results:start -->

### Indian and South Asian English

| Model | Device | Clean WER / CER | Phone WER [95% CI] | Phone CER | Conversation WER | Phone RTF | Joined WER | Tail edits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| parakeet | ARM | 14.2 / 5.8 | 17.1 [12.2, 22.1] | 8.6 | 6.6 [4.8, 8.7] | 0.069 | 22.0 | 3 |
| base.en | ARM | 30.8 / 16.6 | 39.3 [31.2, 47.9] | 23.1 | 8.4 [5.8, 11.0] | 0.205 | 44.1 | 9 |
| tiny.en | ARM | 41.2 / 22.5 | 50.2 [40.4, 60.7] | 31.2 | 9.8 [7.2, 12.8] | 0.100 | 51.6 | 8 |
| nemotron | ARM | 20.6 / 10.6 | 30.6 [24.4, 36.5] | 17.2 | 10.9 [8.9, 13.2] | 0.194 | 28.0 | 6 |
| qwen17 | T4 | 9.7 / 4.8 | 14.4 [9.6, 20.1] | 8.0 | 3.0 [1.7, 4.3] | 0.135 | 15.6 | 1 |
| large-v3 | T4 | 13.3 / 7.1 | 19.7 [13.4, 27.1] | 11.4 | 4.1 [2.9, 5.3] | 0.079 | 19.4 | 3 |
| turbo | T4 | 15.4 / 8.1 | 17.3 [12.4, 22.9] | 9.4 | 5.3 [3.7, 6.9] | 0.054 | 24.2 | 6 |
| qwen06 | T4 | 12.6 / 5.8 | 18.5 [13.5, 23.6] | 10.2 | 5.7 [3.7, 8.1] | 0.127 | 21.5 | 2 |

### Hindi

| Model | Device | Clean WER / CER | Phone WER [95% CI] | Phone CER | Conversation OIWER | Phone RTF | Joined WER | Tail edits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nemotron | ARM | 15.5 / 7.6 | 18.6 [15.0, 22.4] | 9.8 | 10.5 [8.6, 12.8] | 0.200 | 21.1 | 4 |
| hi-tiny | ARM | 22.5 / 12.4 | 30.9 [25.9, 36.5] | 20.6 | 19.6 [14.3, 26.4] | 0.137 | 33.0 | 7 |
| hi-base | ARM | 30.4 / 21.9 | 37.8 [27.7, 51.4] | 27.6 | 26.4 [13.2, 45.4] | 0.237 | 30.6 | 7 |
| hi-swift | ARM | 102.3 / 118.8 | 103.6 [102.1, 105.3] | 119.4 | 48.1 [37.9, 59.9] | 0.134 | 101.7 | 8 |
| qwen17 | T4 | 15.0 / 5.9 | 16.3 [13.6, 19.5] | 6.9 | 9.1 [6.0, 12.9] | 0.440 | 22.6 | 4 |
| qwen06 | T4 | 20.9 / 13.0 | 26.5 [22.4, 30.8] | 16.9 | 14.2 [10.9, 18.3] | 0.417 | 31.2 | 4 |
| large-v3 | T4 | 32.0 / 14.7 | 33.2 [29.4, 37.5] | 14.6 | 24.2 [18.3, 34.1] | 0.164 | 45.1 | 6 |
| vasista | T4 | 17.0 / 8.8 | 24.0 [19.5, 28.9] | 15.2 | 24.8 [19.4, 31.3] | 0.039 | 51.0 | 12 |
| turbo | T4 | 31.7 / 13.9 | 38.3 [34.4, 43.0] | 18.3 | 29.6 [25.2, 34.7] | 0.049 | 46.2 | 8 |
| hi-shunya | T4 | 38.3 / 27.5 | 44.2 [40.4, 48.2] | 30.1 | 37.9 [32.5, 43.3] | 0.087 | 56.6 | 7 |
| hi-apex | T4 | 102.0 / 119.2 | 102.4 [101.2, 103.7] | 118.6 | 43.3 [33.6, 55.2] | 0.036 | 100.0 | 5 |
| hi-prime | T4 | 101.7 / 119.0 | 102.0 [100.8, 103.3] | 118.1 | 48.5 [37.2, 61.8] | 0.077 | 100.0 | 7 |

### Hinglish

Except for the original-script column, this table uses the shared Roman spelling rules.

| Model | Device | Phone WER / CER, original scripts | Clean WER / CER | Phone WER [95% CI] | Phone CER | Whole notes, Roman WER | Phone RTF | Joined WER | Tail edits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nemotron | ARM | 65.9 / 66.8 | 51.8 / 39.0 | 54.1 [43.4, 65.3] | 39.3 | 9.4 [5.2, 14.7] | 0.209 | 56.5 | 4 |
| hi-tiny | ARM | 105.4 / 104.7 | 104.1 / 84.0 | 99.1 [72.4, 132.3] | 80.1 | 20.2 [14.5, 26.3] | 0.198 | 102.3 | 11 |
| hi-base | ARM | 98.9 / 91.2 | 106.2 / 81.9 | 90.9 [63.6, 122.4] | 66.8 | 23.5 [12.8, 37.4] | 0.433 | 83.3 | 4 |
| hi-swift | ARM | 135.0 / 100.0 | 56.8 / 34.4 | 95.5 [49.2, 181.3] | 43.3 | 25.5 [21.3, 30.0] | 0.205 | 59.6 | 5 |
| qwen17 | T4 | 62.1 / 63.8 | 47.3 / 34.6 | 50.9 [40.3, 61.5] | 36.0 | 9.1 [5.6, 12.8] | 0.443 | 60.5 | 6 |
| large-v3 | T4 | 60.2 / 53.7 | 50.4 / 34.3 | 52.5 [41.6, 63.6] | 35.9 | 12.7 [8.1, 17.6] | 0.170 | 57.9 | 4 |
| qwen06 | T4 | 58.8 / 52.8 | 49.1 / 33.6 | 52.1 [40.9, 63.4] | 35.4 | 13.7 [8.4, 19.7] | 0.373 | 57.6 | 7 |
| vasista | T4 | 67.1 / 66.9 | 58.4 / 42.3 | 59.8 [49.0, 70.9] | 44.5 | 15.6 [10.4, 21.2] | 0.044 | 70.9 | 6 |
| hi-shunya | T4 | 44.1 / 33.1 | 47.5 / 31.8 | 40.0 [29.3, 51.0] | 22.3 | 17.3 [12.4, 22.7] | 0.081 | 59.1 | 5 |
| turbo | T4 | 65.4 / 64.5 | 48.9 / 40.4 | 59.1 [43.0, 78.2] | 45.1 | 20.2 [14.9, 26.1] | 0.074 | 60.2 | 7 |
| hi-prime | T4 | 98.2 / 91.8 | 55.2 / 32.7 | 56.6 [45.7, 67.8] | 33.7 | 23.3 [19.6, 27.6] | 0.102 | 59.4 | 5 |
| hi-apex | T4 | 97.7 / 91.9 | 54.6 / 33.4 | 56.6 [46.0, 67.8] | 34.8 | 23.6 [20.0, 28.0] | 0.059 | 59.6 | 5 |

### CPU cost and controls

| Model | Load, s | Peak RSS, MiB | Joined English RTF | Hindi RTF | Hinglish RTF | Control words |
| --- | --- | --- | --- | --- | --- | --- |
| base.en | 0.70 | 429 | 0.051 | n/a | n/a | 0 |
| hi-base | 0.37 | 429 | n/a | 0.225 | 0.356 | 0 |
| hi-swift | 0.42 | 467 | n/a | 0.090 | 0.077 | 0 |
| hi-tiny | 0.26 | 358 | n/a | 0.119 | 0.155 | 0 |
| nemotron | 4.39 | 1379 | 0.144 | 0.181 | 0.180 | 0 |
| parakeet | 8.42 | 1587 | 0.069 | n/a | n/a | 0 |
| tiny.en | 0.53 | 341 | 0.033 | n/a | n/a | 0 |

The 8 T4 runs produced 0 words across 48 control trials.

Runs with four consecutive repetitions and the number of affected inputs include hi-base (18), hi-swift (1), hi-tiny (16), hi-shunya (2), large-v3 (2), turbo (2).

Runs with empty transcripts for speech and the number of affected inputs include nemotron (2).

<!-- results:end -->

[results.json](results.json) contains timings, per-control word counts, both scripts' error rates and bootstrap ranges. We flag any sequence of one to eight words that appears four times in succession in a hypothesis when the reference lacks such a repeat. A flag calls for review. A person can also repeat words. Peak RSS covers the Python process, libraries, VAD and weights. Load time starts after importing faster-whisper, before initialising a model. We used local weights on CPU. GPU load figures can include downloads and imports, so we exclude them from the comparison.

## Test sets

[clips.tsv](clips.tsv) records source IDs, lengths and join order. The seed is 561228. All test recordings are public. The checkout contains no recordings, speaker profiles or raw hypotheses. The support prompts are public.

| Set | Selection and source | Licence |
| --- | --- | --- |
| English | 48 Common Voice 13 test clips, 46 speakers, from the [English mirror](https://huggingface.co/datasets/BinAlsadiq/common_voice_13_0_en_test). The accent label covers India, Pakistan and Sri Lanka. | CC0 |
| Hindi | 48 clips sampled from [Google FLEURS hi_in test](https://huggingface.co/datasets/google/fleurs), using the raw sentence column. Different takes can repeat a sentence. | CC BY 4.0 |
| Hinglish | 48 [MUCS 2021 Hindi-English test](https://www.openslr.org/104/) segments lasting 3 to 25 seconds with Latin and Devanagari letters. These are software tutorials. Several transcripts drift across segment boundaries. Treat absolute error here cautiously. | CC BY-SA 4.0 |
| Conversation | 32 speakers each in Voice Arena Monsoon [Indian English](https://huggingface.co/datasets/VoiceArena/MonsoonASR-Open-ASR-leaderboard-en-IN) and [Hindi](https://huggingface.co/datasets/VoiceArena/MonsoonASR-Open-ASR-leaderboard-hi-IN). One clip per speaker, 3 to 24 seconds. English uses shard 0 of 4. Hindi uses its only shard. | CC BY 4.0 |
| Whole support recordings | Eight WAV files each from HumynLabs [airline](https://huggingface.co/datasets/HumynLabs/airline-customersupport-Hinglish-audio), [banking](https://huggingface.co/datasets/HumynLabs/banking-customersupport-hinglish-audio) and [shopping](https://huggingface.co/datasets/HumynLabs/e-commerce-customersupport-hinglish-audio). We rendered the three supplied Roman prompts in mixed script. Speakers can depart from the prompt. IDs hash the source filenames to omit names. | CC BY 4.0 |

The phone copies add white noise at 20 dB signal-to-noise ratio, then use FFmpeg libopus at 16 kbps mono in VoIP mode. We decoded to 16 kHz and stored lossless FLAC. This approximates a messaging app. It omits clipping, packet loss, reverberation and background voices. We joined the noisy clips with 500 ms pauses into notes of 132, 265 and 195 seconds respectively. Three durations of silence and Gaussian noise alone (5, 15 and 35 seconds) check the whole pipeline. VAD can reject these before the model sees them.

## Scoring

[score.py](score.py) applies Unicode NFKC and case folding. It removes apostrophes and format characters, maps decimal digits to ASCII, keeps letters, numbers and combining marks, and turns other characters into spaces. It collapses whitespace. It leaves spoken numbers and digit strings distinct. We divide the sum of Levenshtein edits by total reference words for WER and by non-space reference code points for CER. Insertions can push either rate above 100%.

For mixed speech we map common loanwords to the same Latin spelling on both sides, then romanise other words with uroman in Hindi mode. The [spelling list](spellings.txt) covers English words in the support prompts and common tutorial vocabulary. We wrote it after seeing mismatches such as "ऑनलाइन बैंकिंग पासवर्ड" versus "online banking password". It changes scoring only. Original-script scores and Voice Arena's independent scoring stay separate. We collapse repeated Latin letters, map "mein" to "men" and fold a post-vowel "m" to "n" at the end or before d, t, k or g. The rules accept some common spelling variants and merge some distinct words. Unlisted loanwords can still differ. [Voice Arena's scorer](https://pypi.org/project/voi-oiwer/) compares each Hindi conversation to its supplied spelling alternatives, including Roman spellings. We keep that score separate.

Each 95% interval uses the 2.5th and 97.5th percentiles of 2,000 clip resamples with replacement. Models use the same resampling indices. The intervals describe these clips. They do not cover a new speaker population, repeated prompts, alignment errors, training overlap or the uncertainty of a single joined note. Collabora lists FLEURS as training material without identifying the split.

## Reproduce

Use Python 3.12, FFmpeg with libopus, and a scratch directory outside the checkout. Review the [model list](models.json) and [licences](research.md) before fetching weights. Run these commands in this directory. Set DATA to the scratch directory first.

```bash
uv venv --python 3.12 "$DATA/v"
source "$DATA/v/bin/activate"
uv pip install -r requirements.txt
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2
bash fetch-data.sh
python prepare.py "$DATA"
python support.py "$DATA"
python monsoon.py "$DATA"
python pack.py "$DATA"
python -m unittest test_score.py
python fetch-models.py parakeet nemotron
bash cpu.sh parakeet nemotron
python score.py "$DATA" "$DATA"/cpu-{parakeet,nemotron}-1.json
```

To convert Collabora and Oriserve checkpoints, install torch 2.8.0 and transformers 4.57.3 in the benchmark environment before running [fetch-models.py](fetch-models.py). Run a single CPU process at nice 19 with two threads. Each checkpoint is a complete JSON file replaced after every item. Use a fresh directory if you change decoding or clip selection.

For a separately approved GPU run, set KC to the kaggle-compute checkout, NOTEBOOK to a private notebook and LABEL to the approved queue job. Start with [smoke.py](smoke.py) and one public Common Voice MP3 uploaded as sample.mp3 together with cuda.py and models.json. Use two T4s. The runner checks both cards and assigns one model per device. Keep Qwen in a separate session because its Transformers version differs.

```bash
export JOBS='[[["large-v3",1],["hi-apex",1]],[["turbo",1],["hi-prime",1]]]'
bash kaggle.sh whisper
export JOBS='[[["qwen17",1]],[["qwen06",1]]]'
bash kaggle.sh qwen
```

After a failed run use RESUME_FILE with the prior checkpoint and a new result filename. Check the runner log for cancellation. Pass complete outputs to score.py once each, redirect to results.json, then run tables.py to refresh these tables.
