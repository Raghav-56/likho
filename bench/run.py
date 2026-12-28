"""Run a single pinned ASR model. Restarting skips completed clips."""
import argparse
import json
import resource
import time
from pathlib import Path

import soundfile as sf
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, collect_chunks, get_speech_timestamps


def chunks(audio):
    options = VadOptions(min_speech_duration_ms=200, max_speech_duration_s=26,
                         min_silence_duration_ms=500, speech_pad_ms=300)
    spans = get_speech_timestamps(audio, options)
    if not spans:
        return []
    return collect_chunks(audio, spans, max_duration=28)[0]


def save(path, obj):
    part = path.with_suffix('.tmp')
    part.write_text(json.dumps(obj, ensure_ascii=False))
    part.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('key')
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--model-dir')
    parser.add_argument('--supplement', choices=['supplement', 'english'])
    parser.add_argument('--beam', type=int, default=1)
    args = parser.parse_args()
    root = args.root
    spec = json.loads(Path('models.json').read_text())[args.key]
    audio = root / 'audio'
    rows = json.loads((root / 'manifest.json').read_text())
    output = root / f'{args.device}-{args.key}-{args.beam}.json'
    start = time.perf_counter()
    if spec.get('runtime') == 'transformers':
        if args.key.startswith('qwen'):
            from qwen import Qwen
            net = Qwen(spec)
        else:
            from hf_asr import NativeASR
            net = NativeASR(args.key, spec)
    elif spec.get('runtime') == 'sherpa-onnx':
        from transducer import Transducer
        net = Transducer(args.model_dir, args.key.startswith('nemotron'))
    else:
        net = WhisperModel(args.model_dir or spec['id'], revision=spec['revision'],
                           device=args.device, cpu_threads=2, num_workers=1,
                           compute_type='int8' if args.device == 'cpu' else 'float16')
    result = dict(model=spec, device=args.device, beam=args.beam,
                  load=time.perf_counter() - start, rows={})
    if output.exists():
        prior = json.loads(output.read_text())
        assert prior['model'] == spec
        result = prior
    selected = []
    for group in spec['groups'] + ['none']:
        subset = [r for r in rows if r['group'] == group]
        selected.extend(r for r in subset
                        if not args.supplement or (r['kind'] in ('support', 'monsoon')
                        and (args.supplement != 'english' or group == 'en')))
    for i, row in enumerate(selected):
        name = row['name']
        if name in result['rows']:
            continue
        samples, rate = sf.read(audio / (name + '.flac'), dtype='float32')
        assert rate == 16000
        lang = 'en' if row['group'] == 'en' or spec['groups'] == ['en'] or spec['id'].startswith('Oriserve/') else 'hi'
        lang = spec.get('language', lang)
        start = time.perf_counter()
        pieces = chunks(samples)
        text = []
        for piece in pieces:
            if spec.get('runtime') in ('sherpa-onnx', 'transformers'):
                text.append(net.decode(piece, lang))
                continue
            segments, _ = net.transcribe(piece, language=lang, task='transcribe', beam_size=args.beam,
                                         temperature=0, condition_on_previous_text=False,
                                         without_timestamps=True, vad_filter=False)
            text.extend(s.text.strip() for s in segments)
        elapsed = time.perf_counter() - start
        result['rows'][name] = dict(text=' '.join(text), elapsed=elapsed, chunks=len(pieces))
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        result['peak_mib'] = max(peak, result.get('peak_mib', 0))
        save(output, result)
        if i % 12 == 0 or i == len(selected) - 1:
            print(args.key, i + 1, '/', len(selected), name, round(elapsed, 2), flush=True)


if __name__ == '__main__':
    main()
