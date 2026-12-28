# Record push delivery with the finished Run

The worker records a Web Push message per subscribed browser in the transaction that finishes a Run. The sender retries pending messages and records accepted deliveries so a restart does not enqueue them again. If the connection drops after the push service accepted a message, a stable Topic and Run ID let the push service coalesce pending deliveries and the browser suppress a repeat it already received.

A subscription belongs to the session that made it. Signing that browser out, signing every browser out or changing the password deletes the subscription and its pending messages, because a message names the file. The app subscribes again after the next sign-in.
