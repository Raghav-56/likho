# Run Likho as a service

These are systemd user units. They run a separate copy of the code, so editing your checkout does not change the live app.

```bash
git clone . ~/.local/share/likho/app && cd ~/.local/share/likho/app
uv sync --frozen --no-dev --extra local
(cd web && npm ci && npm run build)

mkdir -p ~/.config/likho ~/.config/systemd/user
cp -n deploy/env.example ~/.config/likho/env && chmod 600 ~/.config/likho/env   # then edit it
cp deploy/likho-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now likho-server likho-worker
loginctl enable-linger   # keeps them running after you log out
```

Set the sign-in password with `likho password --file FILE`, using the same environment file.

Put a reverse proxy with HTTPS in front. The phone app, the share menu and notifications need HTTPS. Pass server-sent events through without buffering. Cloudflare's free plan refuses uploads over 100 MB, so set `LIKHO_MAX_BYTES=95000000` behind it.

Back up the folder in `LIKHO_DATA_DIR`. It holds the recordings, the database and the keys.
