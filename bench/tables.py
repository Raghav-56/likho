"""Generate the comparison tables in README.md from complete, paired runs."""
import json
from pathlib import Path

START = '<!-- results:start -->'
END = '<!-- results:end -->'


def number(value):
    return f'{value:.1f}'


def interval(rate):
    return f'{rate[0]:.1f} [{rate[1]:.1f}, {rate[2]:.1f}]'


def table(headings, rows):
    lines = [headings, ['---'] * len(headings), *rows]
    return '\n'.join('| ' + ' | '.join(map(str, row)) + ' |' for row in lines)


def name(key):
    return key.split('-', 1)[1].rsplit('-', 1)[0]


def render(data):
    sections = []
    for group, title in [('en', 'Indian and South Asian English'), ('hi', 'Hindi'),
                         ('hinglish', 'Hinglish')]:
        sections.append('### ' + title)
        roman = group == 'hinglish'
        extra = 'support' if roman else 'monsoon'
        metric = 'roman_wer' if roman else 'wer'
        char = 'roman_cer' if roman else 'cer'
        extra_metric = 'oiwer' if group == 'hi' else metric
        label = {'hi': 'Conversation OIWER', 'en': 'Conversation WER',
                 'hinglish': 'Whole notes, Roman WER'}[group]
        headings = ['Model', 'Device', 'Clean WER / CER', 'Phone WER [95% CI]',
                    'Phone CER', label, 'Phone RTF', 'Joined WER', 'Tail edits']
        if roman:
            headings.insert(2, 'Phone WER / CER, original scripts')
            sections.append('Except for the original-script column, this table uses the shared Roman spelling rules.')
        rows = []
        for key, r in data.items():
            if group not in r:
                continue
            part = r[group]
            clean, phone, joined = part['clean'], part['phone'], part['joined']
            line = [name(key), 'T4' if r['device'] == 'cuda' else 'ARM',
                    f"{number(clean[metric][0])} / {number(clean[char][0])}",
                    interval(phone[metric]), number(phone[char][0]), interval(part[extra][extra_metric]),
                    f"{phone['rtf']:.3f}", number(joined[metric]), joined['last12_edits']]
            if roman:
                line.insert(2, f"{number(phone['wer'][0])} / {number(phone['cer'][0])}")
            rows.append((r['device'], part[extra][extra_metric][0], line))
        sections.append(table(headings, [x[-1] for x in sorted(rows)]))
    sections.append('### CPU cost and controls')
    rows = []
    for key, r in sorted(data.items()):
        if r['device'] != 'cpu':
            continue
        rows.append([name(key), f"{r['load']:.2f}", round(r['peak_mib']),
                     *[f"{r[g]['joined']['rtf']:.3f}" if g in r else 'n/a'
                       for g in ['en', 'hi', 'hinglish']], sum(r['controls'].values())])
    sections.append(table(['Model', 'Load, s', 'Peak RSS, MiB', 'Joined English RTF',
                           'Hindi RTF', 'Hinglish RTF', 'Control words'], rows))
    gpu = [r for r in data.values() if r['device'] == 'cuda']
    if gpu:
        sections.append(f"The {len(gpu)} T4 runs produced {sum(sum(r['controls'].values()) for r in gpu)} "
                        f"words across {sum(len(r['controls']) for r in gpu)} control trials.")
    for key, desc in [('repeated', 'four consecutive repetitions'),
                      ('empty', 'empty transcripts for speech')]:
        counts = [f"{name(k)} ({len(r[key])})" for k, r in sorted(data.items()) if r[key]]
        if counts:
            sections.append(f"Runs with {desc} and the number of affected inputs include "
                            + ', '.join(counts) + '.')
        else:
            sections.append(f"No run produced {desc}.")
    return '\n\n'.join(sections)


if __name__ == '__main__':
    path = Path('README.md')
    before, rest = path.read_text().split(START)
    _, after = rest.split(END)
    content = render(json.loads(Path('results.json').read_text()))
    path.write_text(before + START + '\n\n' + content + '\n\n' + END + after)
