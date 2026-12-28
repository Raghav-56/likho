import { clock, laneDown, queue } from './state';
import type { Language, Note, Quality, Script, Transcript, Urgency } from './types';

export const URGENCY: Record<Urgency, string> = { now: 'Now', hour: 'Within the hour', day: 'Within a day' };
export const QUALITY: Record<Quality, string> = { quick: 'Quick', better: 'Better', best: 'Best' };
/** Better uses the same model as Quick today, so it is shown but not offered. See ADR 0016. */
export const OFFERED = { quick: QUALITY.quick, best: QUALITY.best };
export const offered = (q: Quality): keyof typeof OFFERED => (q === 'best' ? 'best' : 'quick');
export const LANGUAGE: Record<Language, string> = {
  auto: 'Detect', en: 'English', hi: 'Hindi', hinglish: 'Hinglish',
};
export const SCRIPT: Record<Script, string> = { auto: 'Automatic', devanagari: 'देवनागरी', roman: 'Roman' };

export const DEVICE = matchMedia('(pointer: coarse)').matches ? 'phone' : 'computer';

const DAY = 86_400_000;
const midnight = (ms: number) => new Date(ms).setHours(0, 0, 0, 0);
const timeOnly = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const dayName = new Intl.DateTimeFormat(undefined, { weekday: 'long' });
const dayMonth = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long' });
const dayMonthYear = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long', year: 'numeric' });

export const time = (iso: string | number) => timeOnly.format(new Date(iso));

export function day(iso: string | number, now = clock.value): string {
  const then = +new Date(iso);
  const days = Math.round((midnight(now) - midnight(then)) / DAY);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days === -1) return 'Tomorrow';
  if (days > 1 && days < 7) return dayName.format(then);
  return (new Date(then).getFullYear() === new Date(now).getFullYear() ? dayMonth : dayMonthYear).format(then);
}

/** A deadline is "within 5 minutes", an estimate "in about 5 minutes". Later times are "by 9:40 pm", "by 8:05 pm tomorrow" */
export function by(iso: string | number, now = clock.value, soon = 'within'): string {
  const then = +new Date(iso);
  const minutes = Math.round((then - now) / 60_000);
  if (minutes <= 1) return `${soon} a minute`;
  if (minutes <= 15) return `${soon} ${minutes} minutes`;
  const label = day(then, now);
  return `by ${time(then)}${label === 'Today' ? '' : ` ${label.toLowerCase()}`}`;
}

export function length(seconds: number | null): string {
  if (seconds == null) return '';
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor(s / 60) % 60;
  const tail = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${tail}` : `${m}:${tail}`;
}

/** The same length in words, for places where 1:15 could be read as a time of day. */
export function lengthInWords(seconds: number): string {
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor(s / 60) % 60;
  return [h && `${h} h`, m && `${m} min`, !h && (s % 60 || !m) && `${s % 60} s`].filter(Boolean).join(' ');
}

export const bytes = (n: number) =>
  n < 1e6 ? `${Math.max(1, Math.round(n / 1000))} KB` : `${(n / 1e6).toFixed(n < 1e7 ? 1 : 0)} MB`;

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export const DEVANAGARI = /[\u0900-\u097f]/;
export const textOf = (t: Transcript | undefined) => t?.edited_text ?? t?.text ?? '';
export const shown = (n: Note) => n.transcripts.find((t) => t.id === n.shown_transcript_id);

export const open = (t: Transcript) => !['done', 'failed', 'cancelled'].includes(t.status);
/** The run the person asked for last. A Preview belongs to another run and is never the answer. */
export function latest(n: Note): Transcript | undefined {
  const asked = n.transcripts.filter((t) => !t.is_preview);
  return asked.reduce<Transcript | undefined>((a, b) => (!a || b.created_at > a.created_at ? b : a), undefined);
}
export const isLate = (t: Transcript) => open(t) && !!t.due_at && Date.parse(t.due_at) < clock.value;

export interface Progress { text: string; detail?: string; tone: 'wait' | 'work' | 'late' | 'bad' | 'off'; done?: number }

function gpuWait(): string {
  const gpu = queue.value?.gpu;
  if (!gpu) return 'Waiting for a GPU';
  if (!gpu.enabled) return 'Waiting for a GPU, which is switched off';
  if (gpu.active) return 'Waiting for its turn on the GPU';
  if (gpu.hours_left_today !== null && gpu.hours_left_today <= 0) return "Waiting for a GPU. Today's GPU hours are used up";
  if (gpu.next_start_at && Date.parse(gpu.next_start_at) > clock.value + 60_000) {
    return `Waiting for a GPU, which starts ${by(gpu.next_start_at, clock.value, 'in about')}`;
  }
  return 'Waiting for a GPU to start';
}

/** What is happening to a run, in words. Null when it is simply done. */
export function describe(t: Transcript): Progress | null {
  switch (t.status) {
    case 'done': return null;
    case 'failed': return { text: "Couldn't write this", detail: t.error ?? undefined, tone: 'bad' };
    case 'cancelled': return { text: 'Cancelled', tone: 'off' };
  }
  const late = isLate(t);
  const tone = late ? 'late' : t.status === 'queued' || t.status === 'waiting_for_gpu' ? 'wait' : 'work';
  const done = t.chunks_total ? t.chunks_done / t.chunks_total : undefined;
  let text = t.status === 'preparing' ? 'Reading the audio'
    : t.status === 'transcribing' ? (done === undefined ? 'Writing' : `Writing, ${Math.floor(done * 100)}% done`)
    : t.status === 'waiting_for_gpu' ? gpuWait()
    : t.queue_position === null ? 'Waiting'
    : t.queue_position <= 1 ? 'Next in line' : `Number ${t.queue_position} in line`;
  const down = laneDown(t);
  if (down) text = t.status === 'queued' || t.status === 'waiting_for_gpu' ? 'Saved, not started' : 'Paused';
  const guess = !down && t.estimated_ready_at && Date.parse(t.estimated_ready_at) > clock.value
    ? `Ready ${by(t.estimated_ready_at, clock.value, 'in about')}` : undefined;
  const due = t.due_at ? (late ? `Late, was due at ${time(t.due_at)}` : undefined) : undefined;
  const wanted = !guess && !late && t.due_at && !down ? `Due ${by(t.due_at)}` : undefined;
  return { text, detail: [due, guess, wanted].filter(Boolean).join('. ') || undefined, tone, done };
}

/** When text asked for at this moment should be ready. */
export function promise(urgency: Urgency, now = clock.value): string {
  const wait = { now: 5 * 60_000, hour: 3_600_000, day: DAY }[urgency];
  return by(now + wait, now);
}
