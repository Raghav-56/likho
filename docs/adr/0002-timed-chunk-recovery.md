# 0002. Transcribe independent windows on the original timeline

Status: Accepted on 2026-12-28.

## Context

A note can run for three hours. One recognition call leaves no progress to resume and can copy silence hallucinations across windows. Cutting hard at a clock interval can split a word.

## Decision

Use FFmpeg over a seekable input file descriptor. Allow only the file descriptor and pipe protocols so a demuxer cannot open external files or network resources. Decode one mono 16 kHz track, bound its duration and reject audio with no signal. Choose window boundaries near quiet points. For local and Kaggle Whisper, keep padding around each cut and enable word timestamps. Align the overlapping words when both windows agree near the cut. Otherwise assign words by the midpoint of their time span. For synchronous providers that return segment timings, cut at quiet points with no overlap.

Store one checkpoint per chunk. A new process can rebuild the same windows and skip saved chunks with matching engine and model revision. Use Silero VAD and disable previous-text conditioning between windows. Local CPU inference runs in a subprocess with a time limit. It loads a model on demand, uses one model at a time and exits after 15 idle minutes. Roman output converts recognized Devanagari and keeps existing Latin text. The observed output script is stored with the run.

## Tradeoffs

An interruption during decode requires another decode. Recognizers can disagree on words near hard cuts. The time-based join keeps the raw ordering and avoids a blind text overlap rule that could remove intentional repetitions. Mechanical transliteration can differ from a speaker's preferred spelling.

## Added on 2026-12-29: a Fallback does not erase text

A Fallback uses another model, so it cannot continue from the saved chunks and starts over. Until it writes text of its own, the text from the earlier attempt stays readable. If the Fallback fails or is cancelled, the Transcript keeps whichever attempt covered more of the recording.
