# 0006. Tell the person with Web Push when a note is ready

Status: Accepted on 2026-12-28.

Work happens in the background, so the person must be able to close the app and still learn that the text is ready. Likho sends a standard Web Push message (VAPID keys made on first start) to each browser that turned notifications on, once per Run when the final Transcript is done or has failed. A Preview does not notify unless its Run is `now`. Messages carry the note's id, name and status, never the transcript text, so nothing private appears on a lock screen or passes through the browser vendor's push service.

Email, WhatsApp and Discord messages were considered. Each needs an account or a login that can expire. Telegram replies stay available through its optional adapter. A pending-notification record is written in the same transaction as the finished Run, so a restart neither loses nor repeats it.
