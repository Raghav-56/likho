// Audio that is on this phone and not yet confirmed by the server.
// An item leaves only after the server has returned a note id for it, or the person removes it.
import { cancelDelete, DELETES, purge, tx } from './db';
import type { Choices, Note, UploadResult } from './types';

export interface OutboxItem {
  id: string;
  name: string;
  type: string;
  size: number;
  blob: Blob;
  added: number;
  source: 'pick' | 'share' | 'record';
  /** staged: choices not confirmed yet. waiting: to be uploaded. failed: needs the person. */
  state: 'staged' | 'waiting' | 'failed';
  choices?: Choices;
  sent?: number;
  tries: number;
  error?: string;
}

export type OutboxMessage =
  | { kind: 'changed' }
  | { kind: 'progress'; id: string; done: number }
  | { kind: 'sent'; item: Receipt }
  | { kind: 'signed-out' }
  | { kind: 'signed-in' };

export interface Receipt { id: string; name: string; note: Note; duplicate: boolean; choices: Choices }

export type Outcome = 'done' | 'offline' | 'signed-out';

export class HttpReply {
  /** ahead: how far the server's clock is ahead of this one, in milliseconds. */
  readonly ahead: number;
  constructor(public status: number, public body: unknown, date: string | null) {
    this.ahead = date ? Date.parse(date) + 500 - Date.now() : 0;
  }
}

export type Send = (item: OutboxItem, form: FormData) => Promise<HttpReply>;

export const items = async () =>
  (await tx<OutboxItem[]>('outbox', 'readonly', (s) => s.getAll())).sort((a, b) => a.added - b.added);
export const putItem = (item: OutboxItem) => tx('outbox', 'readwrite', (s) => s.put(item));
export const removeItem = (id: string) => tx('outbox', 'readwrite', (s) => s.delete(id));

const EXTENSIONS: Record<string, string> = {
  'audio/ogg': 'ogg', 'audio/webm': 'webm', 'audio/mpeg': 'mp3', 'audio/mp4': 'm4a', 'audio/wav': 'wav',
  'video/mp4': 'mp4', 'video/webm': 'webm',
};

export async function stage(
  files: { blob: Blob; name?: string }[], source: OutboxItem['source'], maxBytes = 200_000_000,
): Promise<string[]> {
  const now = Date.now();
  const made = files.map(({ blob, name }, index): OutboxItem => {
    const type = blob.type || 'application/octet-stream';
    const error = blob.size === 0 ? 'This file is empty.'
      : blob.size > maxBytes ? `This file is larger than ${Math.round(maxBytes / 1e6)} MB, the most Likho accepts.`
      : undefined;
    return {
      id: crypto.randomUUID(),
      name: name || `Voice note.${EXTENSIONS[type.split(';')[0]] ?? 'audio'}`,
      type, size: blob.size, blob, added: now + index / 1000, source,
      state: error ? 'failed' : 'staged', tries: 0, error,
    };
  });
  await tx('outbox', 'readwrite', (s) => { for (const item of made) s.put(item); });
  return made.map((item) => item.id);
}

function reason(reply: HttpReply): string {
  const detail = (reply.body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  if (reply.status === 413) return 'This file is larger than the server accepts.';
  return `The server refused this file (error ${reply.status}).`;
}

/**
 * A try can find an earlier try of its own, whose reply was lost. Browsers also resend a request by themselves
 * when a connection drops. If the note was made after the person tapped Send, this Send made it.
 */
function madeByThisSend(item: OutboxItem, note: Note, ahead: number): boolean {
  return Date.parse(note.created_at) > (item.sent ?? 0) + ahead - 1000;
}

async function sendOne(item: OutboxItem, send: Send, tell: (m: OutboxMessage) => void): Promise<Outcome> {
  item = { ...item, tries: item.tries + 1 };
  await putItem(item);
  const form = new FormData();
  for (const [key, value] of Object.entries(item.choices!)) form.append(key, value);
  form.append('files', item.blob, item.name);
  let reply: HttpReply;
  try {
    reply = await send(item, form);
  } catch {
    tell({ kind: 'progress', id: item.id, done: -1 });
    return 'offline';
  }
  if (reply.status === 401) return 'signed-out';
  if (reply.status === 429 || reply.status >= 500) return 'offline';
  const result = (reply.body as { items?: UploadResult[] } | null)?.items?.[0];
  if (reply.status < 300 && result?.note?.id) {
    // Sending the same audio again means that the person wants it, so a delete still waiting is dropped.
    if (result.duplicate) await cancelDelete(result.note.id);
    await removeItem(item.id);
    tell({
      kind: 'sent',
      item: {
        id: item.id, name: item.name, note: result.note, choices: item.choices!,
        duplicate: result.duplicate && !madeByThisSend(item, result.note, reply.ahead),
      },
    });
    return 'done';
  }
  // A 2xx answer that is not ours (a captive Wi-Fi page, for example) is not a receipt.
  if (reply.status < 300 && !result) return 'offline';
  await putItem({ ...item, state: 'failed', error: result?.error ?? reason(reply) });
  tell({ kind: 'changed' });
  return 'done';
}

/** Uploads everything waiting, two at a time. Only one tab or service worker does this at once. */
export function flush(send: Send, tell: (m: OutboxMessage) => void, wait = false): Promise<Outcome | 'busy'> {
  return navigator.locks.request('likho-outbox', { ifAvailable: !wait }, async (lock) => {
    if (!lock) return 'busy';
    const tried = new Set<string>();
    let outcome: Outcome = 'done';
    const next = async () => {
      const item = (await items()).find((i) => i.state === 'waiting' && !tried.has(i.id));
      if (item) tried.add(item.id);
      return item;
    };
    // Picking is serialised so that the two lanes never take the same item.
    let picking: Promise<OutboxItem | undefined> = Promise.resolve(undefined);
    const lane = async () => {
      while (outcome === 'done') {
        picking = picking.then(next);
        const item = await picking;
        if (!item) return;
        const result = await navigator.locks.request(DELETES, { mode: 'shared' }, () => sendOne(item, send, tell));
        if (result !== 'done') outcome = result;
      }
    };
    await Promise.all([lane(), lane()]);
    if ((outcome as Outcome) === 'signed-out') { await purge(); tell({ kind: 'signed-out' }); }
    return outcome;
  });
}
