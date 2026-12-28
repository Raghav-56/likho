#!/usr/bin/env bash
set -eu
: "${DATA:?Set DATA to an empty directory outside the checkout}"
mkdir -p "$DATA"
checksums="$PWD/sources.sha256"
cd "$DATA"
fetch() {
    if [[ ! -e "$1" ]]; then
        curl --fail --silent --show-error --location --retry 2 --max-time 900 "$2" -o "$1.part"
        mv "$1.part" "$1"
    fi
}
hf=https://huggingface.co/datasets
fetch cv.zip "$hf/BinAlsadiq/common_voice_13_0_en_test/resolve/0b269caafec1cfbcfcb79c11b3c192daa9a8a47c/data.zip"
fleurs="$hf/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/hi_in"
fetch hi.tsv "$fleurs/test.tsv"
fetch hi.tgz "$fleurs/audio/test.tar.gz"
fetch mucs.tgz https://openslr.trmal.net/resources/104/Hindi-English_test.tar.gz
fetch monsoon.parquet "$hf/VoiceArena/MonsoonASR-Open-ASR-leaderboard-hi-IN/resolve/a4b7375e9adea16c16100295976cdb0aabd9fb6d/data/test-00000-of-00001.parquet"
fetch men.parquet "$hf/VoiceArena/MonsoonASR-Open-ASR-leaderboard-en-IN/resolve/bc1da7b42ef6e2853123c97bf6d22067e4802d11/data/test-00000-of-00004.parquet"
sha256sum --check "$checksums"
