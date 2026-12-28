import type { Segment } from './types';

export interface Pair { start: number; end: number; a: Word[]; b: Word[] }
export interface Word { text: string; changed: boolean }

const bare = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{M}\p{N}]/gu, '');

/** Marks words that are not in the longest common subsequence. Rows are short, so O(n·m) is fine. */
export function words(a: string, b: string): [Word[], Word[]] {
  const x = a.split(/\s+/).filter(Boolean);
  const y = b.split(/\s+/).filter(Boolean);
  const plain = (list: string[], changed: boolean) => list.map((text) => ({ text, changed }));
  if (x.length * y.length > 250_000) return [plain(x, false), plain(y, false)];
  const xs = x.map(bare);
  const ys = y.map(bare);
  const width = y.length + 1;
  const table = new Uint16Array((x.length + 1) * width);
  for (let i = x.length - 1; i >= 0; i--) {
    for (let j = y.length - 1; j >= 0; j--) {
      table[i * width + j] = xs[i] === ys[j]
        ? table[(i + 1) * width + j + 1] + 1
        : Math.max(table[(i + 1) * width + j], table[i * width + j + 1]);
    }
  }
  const left = plain(x, true);
  const right = plain(y, true);
  for (let i = 0, j = 0; i < x.length && j < y.length;) {
    if (xs[i] === ys[j]) { left[i++].changed = false; right[j++].changed = false; }
    else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) i++;
    else j++;
  }
  return [left, right];
}

/** Lines up two timed transcripts: a row ends where both have a break at about the same moment. */
export function align(a: Segment[], b: Segment[]): Pair[] {
  const rows: Pair[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    const start = Math.min(a[i]?.start ?? Infinity, b[j]?.start ?? Infinity);
    const left: Segment[] = [];
    const right: Segment[] = [];
    let endA = start;
    let endB = start;
    do {
      const nextA = a[i]?.end ?? Infinity;
      const nextB = b[j]?.end ?? Infinity;
      if (nextA <= nextB) { left.push(a[i++]); endA = nextA; }
      if (nextB <= nextA) { right.push(b[j++]); endB = nextB; }
    } while ((i < a.length || j < b.length) && !(Math.abs(endA - endB) < 0.6 && left.length && right.length));
    const text = (list: Segment[]) => list.map((s) => s.text.trim()).join(' ');
    const [wa, wb] = words(text(left), text(right));
    rows.push({ start, end: Math.max(endA, endB), a: wa, b: wb });
  }
  return rows;
}
