#!/usr/bin/env bash
set -eu
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 NUMEXPR_NUM_THREADS=1
export HF_HUB_OFFLINE=1
for key in "$@"; do
    case "$key" in
        nemotron|nemotron-auto|parakeet) dir=$("$DATA/v/bin/python" -c "import json;print(json.load(open('models.json'))['$key']['id'].replace('/','_'))") ;;
        hi-*) dir="ct-${key#hi-}" ;;
        *) dir="Systran_faster-whisper-$key" ;;
    esac
    nice -n 19 timeout 5400 "$DATA/v/bin/python" run.py "$DATA" "$key" --model-dir "$DATA/$dir"
done
