# Build the web app with Preact and a hand-written service worker

The app is used mostly on a mid-range Android phone, so it must open fast and work with no connection. It uses Preact with signals, plain CSS and Vite, and ships as one script, one stylesheet and one font family (Anek Devanagari, SIL Open Font License, bundled). Nothing is requested from another site at run time.

The service worker is about 120 lines of our own code. It does four things that depend on each other: serve the app offline, receive shared files, finish uploads in the background, and show notifications.

## Considered options

- **Workbox.** It covers the offline cache well, but its background queue replays stored requests and cannot show which notes are still on the phone, or stop for a sign-in.
- **React, or a component library.** Several times the script size for about six screens.
- **Pages rendered by the Python server.** The app must open and accept a shared file without the server.
