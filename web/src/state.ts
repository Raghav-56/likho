import { batch, computed, effect, signal } from '@preact/signals';
import { api, ApiError, reachable, signedIn, upload } from './api';
import { cacheClear, cacheGet, cachePut, tx } from './db';
import {
  flush, items, putItem, removeItem, stage, type OutboxItem, type OutboxMessage, type Receipt,
} from './outbox';
import { offered } from './format';
import type { Choices, Note, Queue, Settings, Transcript } from './types';

const PAGE = 50;

export const notes = signal<ReadonlyMap<string, Note>>(new Map());
export const query = signal('');
export const found = signal<string[] | null>(null);
export const more = signal(true);
export const loaded = signal(false);
export const queue = signal<Queue | null>(null);
export const settings = signal<Settings | null>(null);
export const outbox = signal<OutboxItem[]>([]);
export const progress = signal<ReadonlyMap<string, number>>(new Map());
export const receipts = signal<ReadonlyMap<string, Receipt>>(new Map());
export const hidden = signal<ReadonlySet<string>>(new Set());
export const toast = signal<{ text: string; action?: string; run?: () => void } | null>(null);
/** Moves once a minute so that "late" and "worker not running" become true without a server event. */
export const clock = signal(Date.now());

/** Notes held with complete text. Lists may carry a shortened form. */
const full = new Set<string>();

export const ordered = computed(() => [...notes.value.values()]
  .filter((n) => !hidden.value.has(n.id))
  .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0)));

export const listed = computed(() => found.value
  ? found.value.map((id) => notes.value.get(id)).filter((n): n is Note => !!n && !hidden.value.has(n.id))
  : ordered.value);

export const unfinished = (t: Transcript) => !['done', 'failed', 'cancelled'].includes(t.status);
const quiet = (seen: string | null) => !seen || clock.value - Date.parse(seen) > 90_000;
export const workerDown = computed(() => !!queue.value && reachable.value && quiet(queue.value.worker_seen_at));
/** Local and GPU work beat separately, so one can stop while the other goes on. */
export function laneDown(t: Transcript): boolean {
  const lanes = queue.value?.lanes_seen_at;
  if (!lanes || !reachable.value) return workerDown.value;
  if (t.status === 'waiting_for_gpu') return quiet(lanes.kaggle);
  // Once started, a Best run may be on the GPU or on its local Fallback. The API does not say which.
  return t.engine === 'kaggle' ? workerDown.value : quiet(lanes.local);
}

let toastTimer = 0;
export function say(text: string, action?: string, run?: () => void, ms = action ? 8000 : 4000) {
  clearTimeout(toastTimer);
  toast.value = { text, action, run };
  toastTimer = window.setTimeout(() => { toast.value = null; }, ms);
}
export const complain = (error: unknown) =>
  say(error instanceof ApiError ? error.message : 'That did not work. Try again.');

// ---- notes

export function keep(list: Note[], complete: boolean) {
  const next = new Map(notes.value);
  for (const note of list) {
    const old = next.get(note.id);
    if (!complete && full.has(note.id)) {
      if (old?.updated_at === note.updated_at) continue;
      full.delete(note.id);
    }
    if (complete) full.add(note.id);
    next.set(note.id, note);
  }
  notes.value = next;
}

/** A note's place in line changes when other notes finish, which does not touch the note itself. */
async function readQueue() {
  const q = await api.queue();
  const next = new Map(notes.value);
  for (const item of q.items) {
    const note = next.get(item.note_id);
    const run = note?.transcripts.find((t) => t.id === item.transcript_id);
    if (!note || !run || item.queue_position === undefined) continue;
    if (run.queue_position === item.queue_position && run.estimated_ready_at === item.estimated_ready_at) continue;
    const moved = { ...run, queue_position: item.queue_position, estimated_ready_at: item.estimated_ready_at ?? null };
    next.set(note.id, { ...note, transcripts: note.transcripts.map((t) => (t === run ? moved : t)) });
  }
  batch(() => { queue.value = q; notes.value = next; });
}

export const isFull = (id: string) => full.has(id);

function forget(id: string) {
  if (!notes.value.has(id)) return;
  const next = new Map(notes.value);
  next.delete(id);
  full.delete(id);
  notes.value = next;
}

export async function loadNote(id: string): Promise<'ok' | 'gone' | 'offline'> {
  try {
    keep([await api.note(id)], true);
    return 'ok';
  } catch (error) {
    if ((error as ApiError).status === 404) { forget(id); return 'gone'; }
    return 'offline';
  }
}

/** Fetches the newest page and drops local copies that the server no longer has. */
export async function refresh() {
  try {
    const page = await api.notes('', 0, PAGE);
    const ids = new Set(page.map((n) => n.id));
    const oldest = page.length === PAGE ? page[page.length - 1].created_at : '';
    batch(() => {
      for (const n of notes.value.values()) if (n.created_at > oldest && !ids.has(n.id)) forget(n.id);
      keep(page, false);
      if (page.length < PAGE) more.value = false;
      loaded.value = true;
    });
    readQueue().catch(() => undefined);
    void fillIn();
  } catch { /* reachable and signedIn already say why */ }
}

/** The newest finished notes are kept whole, so their text can be copied with no connection. */
async function fillIn() {
  for (const n of ordered.value.slice(0, 20)) {
    if (n.shown_transcript_id && !full.has(n.id) && await loadNote(n.id) === 'offline') return;
  }
}

let paging = false;
export async function loadMore() {
  if (paging || !loaded.value || !more.value || found.value) return;
  paging = true;
  try {
    // Step back a little: a delete elsewhere shifts the pages.
    const page = await api.notes('', Math.max(0, notes.value.size - 5), PAGE);
    const before = notes.value.size;
    keep(page, false);
    more.value = page.length === PAGE && notes.value.size > before;
  } catch { /* shown by the connection message */ }
  paging = false;
}

let searching: AbortController | undefined;
export async function search(text: string) {
  query.value = text;
  searching?.abort();
  const q = text.trim();
  if (!q) { found.value = null; return; }
  const mine = searching = new AbortController();
  await new Promise((r) => setTimeout(r, 200));
  if (mine.signal.aborted) return;
  let ids: string[];
  try {
    const list = await api.notes(q, 0, 200, mine.signal);
    if (mine.signal.aborted) return;
    keep(list, false);
    ids = list.map((n) => n.id);
  } catch {
    if (mine.signal.aborted) return;
    const low = q.toLowerCase();
    ids = ordered.value.filter((n) => n.filename.toLowerCase().includes(low) || n.transcripts.some((t) =>
      (t.edited_text ?? t.text).toLowerCase().includes(low))).map((n) => n.id);
  }
  found.value = ids;
}

// ---- live changes

const changed = new Set<string>();
let changeTimer = 0;
function onChange(id: string) {
  changed.add(id);
  changeTimer ||= window.setTimeout(async () => {
    changeTimer = 0;
    const ids = [...changed];
    changed.clear();
    if (ids.length > 6) await refresh();
    else {
      await Promise.all(ids.map(loadNote));
      await readQueue().catch(() => undefined);
    }
  }, 400);
}

let source: EventSource | undefined;
let retry = 0;
export const live = signal(false);
function listen() {
  source?.close();
  clearTimeout(retry);
  if (!signedIn.value) return;
  const s = source = new EventSource('/api/events');
  s.onopen = () => { live.value = true; void refresh(); };
  s.addEventListener('reset', () => void refresh());
  s.addEventListener('change', (e) => {
    const data = JSON.parse((e as MessageEvent).data) as { note_id: string; kind: string };
    if (data.kind === 'deleted') forget(data.note_id);
    else onChange(data.note_id);
  });
  s.onerror = () => {
    live.value = false;
    if (s.readyState !== EventSource.CLOSED) return;
    retry = window.setTimeout(listen, 15_000);
  };
}

// ---- outbox

const channel = new BroadcastChannel('likho');
export async function reloadOutbox() { outbox.value = await items(); }

function setProgress(id: string, done: number) {
  const next = new Map(progress.value);
  if (done < 0) next.delete(id); else next.set(id, done);
  progress.value = next;
}

function onOutbox(message: OutboxMessage) {
  if (message.kind === 'progress') return setProgress(message.id, message.done);
  if (message.kind === 'signed-out') { signedIn.value = false; return; }
  if (message.kind === 'sent') {
    const { item } = message;
    batch(() => {
      outbox.value = outbox.value.filter((i) => i.id !== item.id);
      setProgress(item.id, -1);
      receipts.value = new Map(receipts.value).set(item.id, item);
      keep([item.note], true);
    });
    localStorage.setItem('sent-once', '1');
    return;
  }
  void reloadOutbox();
}
channel.onmessage = (e) => onOutbox(e.data);
const tell = (message: OutboxMessage) => { onOutbox(message); channel.postMessage(message); };

let again = 0;
let wait = 2000;
export async function pump() {
  clearTimeout(again);
  if (signedIn.value === false || !outbox.value.some((i) => i.state === 'waiting')) return;
  const outcome = await flush(upload((id, done) => tell({ kind: 'progress', id, done })), tell);
  await reloadOutbox();
  if (outcome === 'done') wait = 2000;
  if (outcome === 'signed-out' || !outbox.value.some((i) => i.state === 'waiting')) return;
  again = window.setTimeout(pump, wait);
  if (outcome === 'offline') wait = Math.min(wait * 2, 60_000);
}

async function askForBackgroundUpload() {
  const registration = await navigator.serviceWorker?.getRegistration();
  const sync = (registration as { sync?: { register(tag: string): Promise<void> } } | undefined)?.sync;
  await sync?.register('outbox').catch(() => undefined);
}

export async function add(files: { blob: Blob; name?: string }[], from: OutboxItem['source']) {
  if (!files.length) return;
  try {
    await stage(files, from, settings.value?.max_bytes);
    void navigator.storage?.persist?.();
  } catch (error) {
    say((error as DOMException).name === 'QuotaExceededError'
      ? 'This device has no room for that. Free some space and add it again.'
      : 'This browser could not save the audio. Add it again.');
  }
  await reloadOutbox();
  channel.postMessage({ kind: 'changed' });
}

/** Marks items as ready to upload with these choices. Returns their ids. */
export async function sendAll(list: OutboxItem[], choices?: Choices): Promise<string[]> {
  for (const item of list) {
    await putItem({
      ...item, state: 'waiting', error: undefined, sent: Date.now(),
      choices: choices ?? item.choices ?? lastChoices(),
    });
  }
  await reloadOutbox();
  channel.postMessage({ kind: 'changed' });
  wait = 2000;
  void pump(); // first, so that this page and its progress bars get the upload, not the service worker
  void askForBackgroundUpload();
  return list.map((i) => i.id);
}

export async function discard(item: OutboxItem) {
  await removeItem(item.id);
  await reloadOutbox();
  say(`Removed ${item.name}`, 'Undo', async () => { await putItem(item); await reloadOutbox(); });
}

// ---- choices, remembered in this browser

const FALLBACK: Choices = { urgency: 'hour', quality: 'quick', language: 'auto', script: 'auto' };
export function pickChoices(from: Choices): Choices {
  return { urgency: from.urgency, quality: offered(from.quality), language: from.language, script: from.script };
}
export function lastChoices(): Choices {
  try {
    const saved = JSON.parse(localStorage.getItem('choices') ?? 'null');
    if (saved) return pickChoices({ ...FALLBACK, ...saved });
  } catch { /* use the defaults */ }
  return settings.value ? pickChoices({ ...FALLBACK, ...settings.value }) : FALLBACK;
}
export const rememberChoices = (choices: Choices) => localStorage.setItem('choices', JSON.stringify(choices));

// ---- delete with undo

// Kept in localStorage as well: Android can close the app without letting it send anything first.
const deleting = new Map<string, number>();
const pendingDeletes = (): string[] => JSON.parse(localStorage.getItem('deleting') ?? '[]');
const savePending = (ids: string[]) => localStorage.setItem('deleting', JSON.stringify(ids));
export function deleteNote(note: Note) {
  hidden.value = new Set(hidden.value).add(note.id);
  savePending([...pendingDeletes(), note.id]);
  deleting.set(note.id, window.setTimeout(() => void commitDelete(note.id), 8000));
  say('Deleted', 'Undo', () => {
    clearTimeout(deleting.get(note.id));
    deleting.delete(note.id);
    savePending(pendingDeletes().filter((id) => id !== note.id));
    show(note.id);
  });
}
function show(id: string) {
  const next = new Set(hidden.value);
  next.delete(id);
  hidden.value = next;
}
async function commitDelete(id: string) {
  clearTimeout(deleting.get(id));
  deleting.delete(id);
  try {
    await api.remove(id);
  } catch (error) {
    // Still pending, so it stays hidden and is tried again on the next connection.
    if ((error as ApiError).status !== 404) return;
  }
  savePending(pendingDeletes().filter((i) => i !== id));
  forget(id);
}
addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') for (const id of [...deleting.keys()]) void commitDelete(id);
});
const finishDeletes = () => Promise.all(pendingDeletes().filter((id) => !deleting.has(id)).map(commitDelete));

// ---- edits typed while Likho could not be reached

export interface Draft { note: string; transcript: string; text: string | null }
export const draftKey = (transcript: string) => `draft:${transcript}`;
export const dropDraft = (transcript: string) => tx('cache', 'readwrite', (s) => s.delete(draftKey(transcript)));
async function sendDrafts() {
  const drafts = await tx<Draft[]>('cache', 'readonly', (s) => s.getAll(IDBKeyRange.bound('draft:', 'draft:\uffff')));
  for (const d of drafts) {
    try {
      keep([await api.edit(d.note, d.transcript, d.text)], true);
    } catch (error) {
      if ((error as ApiError).status !== 404) return;
    }
    await dropDraft(d.transcript);
  }
}

// ---- start

export async function signOut(all: boolean) {
  await finishDeletes();
  await sendDrafts();
  await api.signOut(all);
  source?.close();
  await cacheClear();
  batch(() => {
    signedIn.value = false;
    notes.value = new Map();
    found.value = null;
    query.value = '';
    loaded.value = false;
    more.value = true;
    settings.value = null;
    queue.value = null;
    receipts.value = new Map();
  });
  full.clear();
}

async function connect() {
  listen(); // refreshes the list once it is open
  settings.value = await api.settings().catch(() => settings.value);
  void pump();
  void finishDeletes();
  void sendDrafts();
}

function wake() {
  clock.value = Date.now();
  if (signedIn.value === false || document.visibilityState !== 'visible') return;
  if (!source || source.readyState === EventSource.CLOSED) listen();
  void refresh();
  wait = 2000;
  void pump();
  void finishDeletes();
  void sendDrafts();
}

export async function start() {
  hidden.value = new Set(pendingDeletes());
  await reloadOutbox();
  const saved = await cacheGet<{ notes: Note[]; full: string[]; settings: Settings | null }>('notes').catch(() => undefined);
  if (saved?.notes.length) {
    const whole = new Set(saved.full);
    keep(saved.notes.filter((n) => !whole.has(n.id)), false);
    keep(saved.notes.filter((n) => whole.has(n.id)), true);
    settings.value = saved.settings;
    loaded.value = true;
  }
  let saving = 0;
  effect(() => {
    const all = ordered.value;
    const config = settings.value;
    clearTimeout(saving);
    if (!signedIn.value) return;
    saving = window.setTimeout(() => {
      const recent = all.slice(0, 200);
      void cachePut('notes', { notes: recent, full: recent.filter((n) => full.has(n.id)).map((n) => n.id), settings: config })
        .catch(() => undefined);
    }, 1500);
  });
  // An open note may have been answered already, so the present value counts as a change too.
  let was: boolean | null = null;
  signedIn.subscribe((now) => { if (now && !was) void connect(); was = now; });
  addEventListener('online', wake);
  document.addEventListener('visibilitychange', wake);
  setInterval(() => { clock.value = Date.now(); }, 30_000);
  // The fallback when the event stream is down, and the heartbeat that notices a stopped worker.
  setInterval(() => {
    if (document.visibilityState !== 'visible' || signedIn.value === false) return;
    if (!live.value) void refresh();
  }, 10_000);
  setInterval(() => {
    if (document.visibilityState === 'visible' && signedIn.value && live.value) {
      readQueue().catch(() => undefined);
    }
  }, 30_000);
  await refresh();
}
