# 0015. Detect the language first

Status: Accepted on 2026-12-29.

When the language is not given, a Quick or Better Run first asks Whisper tiny whether the opening is English or Hindi, using up to three windows of 24 seconds. English goes to Parakeet and Hindi or Hinglish to Nemotron. If it is unsure, Nemotron decides for itself.

Nemotron can detect the language alone, and on Hindi and Hinglish it loses almost nothing by doing so. On Indian English it often answers in Hindi: its errors rose from 10.9% to 44.5% of words on conversation. Sending English to Parakeet avoids that, and Parakeet is also the better English model.

On 379 public clips, Whisper tiny told English from Hindi and Hinglish 356 times (94%): 124 of 129 English, 120 of 129 Hindi and 112 of 121 Hinglish. Run `bench/langid.py` to repeat it. In the misses we looked at, it was mostly unsure, and an unsure answer goes to Nemotron. It adds about a second per window.

## Considered options

- **Always use Nemotron.** One model in memory, but English suffers as above.
- **Whisper base.** It took twice as long and tiny was already good enough.
- **Ask the person every time.** They can still say it, but a shared note should work without it.

## Consequences

A note that opens in one language and moves to another is written by one model. Saying `hinglish` avoids the guess. Best uses the same step and tells Qwen the answer. Left alone, Qwen guesses for every window, and one window of an English test note came back in Hindi letters. Naming the language did not make it worse on 87 clips: 2.8% against 3.0% for English, 20.1% against 20.4% for Hindi, and 9.3% both ways for Hinglish.
