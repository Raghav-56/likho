# Build around existing inference

Likho needs one durable receipt for a Note and independent histories for its Runs, even when a model or Kaggle fails. Build these parts in a small FastAPI application and reuse FFmpeg, existing inference runtimes and kaggle-compute. Scriberr and AnySub cover local transcription and subtitles, but adopting either would mean replacing how it accepts Notes, schedules work and keeps earlier Transcripts. [Reuse research](../reuse.md)
