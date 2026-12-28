"""Fetch requested public CPU checkpoints and convert the Hindi fine-tunes."""
import json
import os
import subprocess
import sys
from pathlib import Path

from huggingface_hub import snapshot_download


def fetch(root, key, spec):
    target = root / spec['id'].replace('/', '_')
    if spec.get('runtime') == 'sherpa-onnx':
        patterns = ['*.int8.onnx', 'tokens.txt']
    elif key.startswith('hi-'):
        patterns = ['*.json', '*.txt', '*.safetensors']
    else:
        patterns = ['model.bin', 'tokenizer.json', 'preprocessor_config.json',
                    'config.json', 'vocabulary.*']
    snapshot_download(repo_id=spec['id'], revision=spec['revision'], local_dir=target,
                      allow_patterns=patterns, max_workers=2)
    if key.startswith('hi-'):
        exported = root / ('ct-' + key[3:])
        if not (exported / 'model.bin').exists():
            subprocess.run(['ct2-transformers-converter', '--model', str(target), '--output_dir',
                            str(exported), '--quantization', 'int8', '--copy_files',
                            'tokenizer.json', 'preprocessor_config.json'], check=True, timeout=600)


if __name__ == '__main__':
    models = json.loads(Path('models.json').read_text())
    if not sys.argv[1:]:
        raise SystemExit('Specify CPU model keys from models.json')
    for key in sys.argv[1:]:
        fetch(Path(os.environ['DATA']), key, models[key])
