# Keep every note in an outbox on the phone until the server confirms it

Shared, picked and recorded audio is written to IndexedDB before anything else happens. An item is removed only when the server's reply contains a note id, or when the person removes it. A recording is written every second while it runs, so a crash loses at most the last second.

The open page uploads, because only a page can report progress. It also registers a Background Sync, so the service worker finishes the job if the page is closed. A Web Lock lets only one of them upload at a time. Each request carries one file, so one bad file cannot fail the others and each has its own progress.

A session that has ended stops the outbox without losing anything. The sign-in page says how many notes are waiting, and signing in sends them.

## Consequences

- The reply to a successful upload can be lost. The retry then gets `duplicate: true` for its own first try. Browsers can also resend a request without telling the page. The app treats both as a normal receipt when the note was created after the person pressed Send, allowing for a difference between the two clocks.
- Shared files wait for one tap on Send, because the share sheet cannot ask for Urgency. If the person leaves first, the files stay listed as not sent.
- Signing out clears saved transcripts from the browser. So does finding that the session was ended elsewhere, in every tab, and the browser remembers it when it is offline. Unsent audio and unsaved edits exist nowhere else, so they stay and are sent after the next sign-in.
- Browsers without Background Sync (Safari, Firefox) upload only while the app is open.
