# Offer only Quick and Best in the web app

The app offers two Quality choices: Quick, on the person's own server, and Best, on a Kaggle GPU. Better uses the same model as Quick today, because no slower CPU model beat it in the benchmark. Offering a choice that changes nothing would mislead.

The API still accepts Better, and the app still names it on Transcripts that have it. A saved default of Better shows as Quick. If a better CPU model is found, Better can return by adding it to `OFFERED` in `web/src/format.ts`, with its hint in `web/src/ui.tsx`.
