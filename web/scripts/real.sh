#!/bin/bash
# Checks web/dist, served by the real server, with the real worker and the fake engine, in a throwaway data directory.
# real.sh WORKDIR [width]. WORKDIR keeps the logs and screenshots.
set -u
work=$1; width=${2:-390}; port=$((8100 + width % 97))
mkdir -p "$work"; data=$(mktemp -d "$work/data-XXXX")
export LIKHO_DATA_DIR=$data LIKHO_FAKE=1 LIKHO_FAKE_DELAY=2
printf 'web-test-password' > "$work/password"
likho=../.venv/bin/likho
$likho password --file "$work/password" || exit 1
$likho serve --port $port > "$work/server-$width.log" 2>&1 & pids=$!
$likho worker > "$work/worker-$width.log" 2>&1 & pids="$pids $!"
trap 'kill $pids 2>/dev/null; wait $pids 2>/dev/null' EXIT
for f in 300 500 700 900; do ffmpeg -v error -y -f lavfi -i "sine=frequency=$f:duration=8" -c:a libopus "$data/tone$f.ogg"; done
for _ in $(seq 40); do curl -sf http://127.0.0.1:$port/health >/dev/null && break; sleep .5; done
URL=http://127.0.0.1:$port AUDIO=$data WIDTH=$width OUT=$work node scripts/real.mjs
