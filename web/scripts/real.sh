#!/bin/bash
# Checks the build against the real server and worker with the fake engine, in a throwaway data directory.
# real.sh WORKDIR [width]. WORKDIR keeps the logs and screenshots.
set -u
work=$1; width=${2:-390}; port=$((8100 + width % 97)); web=$((port + 100))
mkdir -p "$work"; data=$(mktemp -d "$work/data-XXXX")
export LIKHO_DATA_DIR=$data LIKHO_FAKE=1 LIKHO_FAKE_DELAY=2 LIKHO_API=http://127.0.0.1:$port
printf 'web-test-password' > "$work/password"
likho=../.venv/bin/likho
$likho password --file "$work/password" || exit 1
$likho serve --port $port > "$work/server-$width.log" 2>&1 & pids=$!
$likho worker > "$work/worker-$width.log" 2>&1 & pids="$pids $!"
npx vite preview --host 127.0.0.1 --port $web --strictPort > "$work/web-$width.log" 2>&1 & pids="$pids $!"
trap 'kill $pids 2>/dev/null; wait $pids 2>/dev/null' EXIT
for f in 300 500 700 900; do ffmpeg -v error -y -f lavfi -i "sine=frequency=$f:duration=8" -c:a libopus "$data/tone$f.ogg"; done
for _ in $(seq 40); do curl -sf http://127.0.0.1:$port/health >/dev/null && curl -sf http://127.0.0.1:$web/ >/dev/null && break; sleep .5; done
URL=http://127.0.0.1:$web AUDIO=$data WIDTH=$width OUT=$work node scripts/real.mjs
