# Likho web app

An installable web app for the Likho server. Preact, TypeScript, Vite and a hand-written service worker. The reasons are in [ADRs 0010 to 0013](../docs/adr/).

## Build

Node 22 or newer.

```sh
cd web
npm ci
npm run build
```

The result is `web/dist`, which the Python server serves at `/`. It is not committed. Installing the app, sharing to it, recording and notifications need HTTPS, or `localhost`.

## Work on it

`npm run mock` serves the last build with an in-memory server at `http://127.0.0.1:8790`. The password is `likho`. With `DEMO=1` it starts with a note in every state and runs work by itself. `npm run dev` reloads on change and passes `/api` to `LIKHO_API`, the mock by default. The service worker runs only in a build, so test sharing and offline use against a build.

## Test

```sh
npx playwright install chromium   # or set CHROMIUM to a Chromium program
npm run build && npm test
```

The reduced `chrome-headless-shell` blocks notifications, so use full Chromium. Every flow runs at 360, 390, 768 and 1280 px against the mock. `scripts/shots.mjs OUTDIR` saves a screenshot of each screen.

| File | Holds |
| --- | --- |
| `src/outbox.ts` | Audio not yet confirmed by the server. Shared by the page and the service worker |
| `src/state.ts` | Notes, live updates, offline copies, delete with undo |
| `src/format.ts` | Every status in words |
| `src/sw.ts` | Offline start, share target, background upload, notifications |

The font is Anek Devanagari under the SIL Open Font License 1.1. All licences are in `public/licenses.txt`.
