#!/usr/bin/env bash
set -euo pipefail
: "${DATA:?Set DATA to the benchmark data directory}"
: "${KC:?Set KC to the kaggle-compute checkout}"
: "${NOTEBOOK:?Set NOTEBOOK to a private benchmark notebook you own}"
: "${LABEL:?Set LABEL to the approved queue job ID}"
: "${JOBS:?Set JOBS to two arrays of model and beam pairs}"
here=$PWD
target=$DATA/${1:?Provide a unique result stem}.json
test ! -e "$target"
args=()
for file in "$DATA"/speech*.zip "$DATA"/manifest.json "$here"/{cuda.py,run.py,models.json,qwen.py,hf_asr.py}; do
    args+=(--upload "$file" "$(basename "$file")")
done
if [[ -n "${RESUME_FILE:-}" ]]; then
    args+=(--upload "$RESUME_FILE" previous.json)
fi
cd "$KC"
start=$(python3 -c "import time; print(time.monotonic())")
uv run --frozen kaggle-compute --notebook "$NOTEBOOK" --label "$LABEL" --internet \
    --start-timeout 420 --run-timeout 4200 "${args[@]}" --env "JOBS=$JOBS" \
    --checkpoint progress.json "$target" --checkpoint-interval "${INTERVAL:-30}" "$here/gpu.py" | python3 -u "$here/timing.py" "$target.timing" "$start"
