# 0007. Sign in once with a password, on a public HTTPS address

Status: Accepted on 2026-12-28.

The phone share sheet needs an installed web app on HTTPS that is reachable at the moment of sharing. A tailnet-only address fails whenever the phone's VPN is off, and HTTP Basic Auth prompts are unreliable inside an installed app and its service worker. So the site is public, and the app has its own sign-in: one password, exchanged for a long-lived `HttpOnly`, `Secure`, `SameSite=Lax` session cookie. State-changing requests with a cookie must also come from the same origin. Sign-in attempts are limited. Scripts and other tools keep using the bearer token, which is a separate secret.

Only a hash of the password and of each session id is stored, and sessions can be ended from the settings page. The server still binds to loopback; the reverse proxy provides HTTPS.
