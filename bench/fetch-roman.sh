#!/usr/bin/env bash
set -euo pipefail
: "${DATA:?Set DATA to the scratch directory}"
mkdir -p "$DATA/roman"
cd "$DATA/roman"
fetch() {
    if [[ ! -e "$1" ]]; then
        curl -fsSL --max-time 180 "$2" -o "$1.part"
        mv "$1.part" "$1"
    fi
}
if [[ ! -e dakshina_dataset_v1.0/hi/romanized/hi.romanized.rejoined.aligned.cased_nopunct.tsv ]]; then
    curl -fsSL --max-time 600 https://storage.googleapis.com/gresearch/dakshina/dakshina_dataset_v1.0.tar |
        tar -xf - --wildcards '*/hi/lexicons/*' '*/hi/romanized/*'
fi
for file in indicxlit-latin-{encoder.int8.onnx,decoder.int8.onnx,vocab.txt}; do
    fetch "$file" "https://huggingface.co/wasi-master/indicxlit-onnx/resolve/d9399ad9426d6e78ffd9a6b1792adb91e480776c/$file"
done
for file in hi.tsv hi-english.tsv; do
    fetch "$file" "https://huggingface.co/flowmind-app/indicxlit-ct2/resolve/4b02ddeab5dcc2355b6070f5b4066aaa320f8d9f/$file"
done
sha256sum --check <<'CHECK'
b27af25ce9b2850b96e1e364f8099ad339bea927920e6dc97ed4510c3c93bf22  hi-english.tsv
fccd8f4e020751361aa3a915335313069ff332b589a309ef979705e681838e03  hi.tsv
2a4d5c65bb619397ed3e807d94afcdb7826ff0d42171d6ea1a694792a9cf7f57  indicxlit-latin-decoder.int8.onnx
a6f8a8642a3fe05c4619500e5f7aada2d691ba7b91be94d5d6c0902e95bd81c2  indicxlit-latin-encoder.int8.onnx
23ff975af338afc2a6223a53f3e1261eefa4dd3438342aee00a5a76b41f2dea7  indicxlit-latin-vocab.txt
CHECK
