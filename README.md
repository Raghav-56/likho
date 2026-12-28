# Likho

Send a voice note, say how soon you need it and how good it should be, and come back for the text. Likho ("write it down") handles English, Hindi and Hinglish.

- Upload from the phone's share menu, the web page, the command line or an API.
- **Urgency** is `now`, `hour` or `day`. The note that is due first is done first.
- **Quality** is `quick`, `better` or `best`. Quick and Better run on your own computer. Best runs on a free Kaggle GPU, and a Quick preview is ready while you wait.
- Hinglish can be written in Hindi letters or the way people type it: "mera order abhi tak nahi aaya". Switching between the two is instant.
- The recording is saved before anything else happens. A restart, a crash or a failed model does not lose it, and finished parts are not repeated.

## What it uses

| | Quick and Better | Best |
| --- | --- | --- |
| English | Parakeet v3, on CPU | Qwen3-ASR 1.7B, on a Kaggle T4 |
| Hindi and Hinglish | Nemotron 3.5, on CPU | Qwen3-ASR 1.7B, on a Kaggle T4 |

We picked these from tests on public recordings with Indian speakers. On natural conversation, Best got 3.0% of English words and 9.1% of Hindi words wrong. Quick got 6.6% and 10.5% wrong. Quick and Better use the same model today, because no slower CPU model did better.

Hinglish is harder to score. On clear, complete customer-service notes, both got about 9% of words wrong, but those notes repeat only three scripts. On noisy phone-quality clips about half the words were wrong, partly because the reference texts are misaligned. The [benchmark](bench/README.md) has every number and its limits.

## Run it

You need Linux or macOS, [uv](https://docs.astral.sh/uv/), FFmpeg and Node 22 or newer. The first note downloads about 700 MB per model. Keep 4 GB of memory free.

```bash
uv sync --extra local
(cd web && npm ci && npm run build)
uv run likho password        # for signing in on the web page
uv run likho serve           # http://127.0.0.1:8765
uv run likho worker          # in a second terminal
```

Then open the page, or use the command line:

```bash
uv run likho send note.ogg --language hinglish --script roman --urgency now --wait
uv run likho send meeting.m4a --quality best --urgency day
uv run likho queue
```

To run it as a service, see [deploy](deploy/README.md). The [API](docs/api.md) includes an endpoint that works with OpenAI transcription clients.

### Best quality on Kaggle

Best needs `kaggle-compute`, a command-line runner for Kaggle sessions that is not public yet, and a **private** Kaggle notebook you own. Set `LIKHO_KAGGLE_PROJECT` to its folder and `LIKHO_KAGGLE_NOTEBOOK` to `owner/notebook`. Likho checks that the notebook is private before it uploads audio, and `LIKHO_KAGGLE_DAILY_HOURS` (default 2) limits GPU use. Without Kaggle, Best uses the Better model and says so on the transcript.

## Where your audio goes

Quick and Better never leave your computer. Best uploads the audio to your private Kaggle session, which ends after the batch. OpenAI-compatible services and Sarvam are off unless you add a key.

## How it is built

One FastAPI server, one worker and a SQLite queue. No Redis, no Docker. Local work and the GPU batch run side by side, so an urgent note never waits for Kaggle. The [decision records](docs/adr) say why, and the [glossary](GLOSSARY.md) fixes the words we use.

```bash
uv run pytest
uv run ruff check
```

## Licence

The code is [MIT](LICENSE). The Hindi spelling list in `likho/data` is [CC BY-SA 4.0](likho/data/README.md). Models download separately under their own licences: Parakeet CC BY 4.0, Nemotron OpenMDW 1.1, Qwen3-ASR Apache 2.0, Whisper MIT.
