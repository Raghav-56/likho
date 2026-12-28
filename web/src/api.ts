import { signal } from '@preact/signals';
import type { Choices, Note, Queue, Settings } from './types';
import { HttpReply, type Send } from './outbox';

/** null until the server has answered once. */
export const signedIn = signal<boolean | null>(null);
/** False after a request fails to reach Likho, whatever the phone says about its connection. */
export const reachable = signal(true);

export class ApiError extends Error {
  constructor(public status: number, message: string, public retryAfter = 0) { super(message); }
  get offline() { return this.status === 0; }
}

/** Moves at every sign-in and sign-out, so that a late reply to an older request says nothing about now. */
let epoch = 0;
signedIn.subscribe(() => { epoch++; });

function seen(status: number, asked: number) {
  reachable.value = status < 502;
  if (asked !== epoch) return;
  if (status === 401) signedIn.value = false;
  else if (status < 300) signedIn.value = true; // a 429 from the sign-in route proves nothing
}

async function call<T>(path: string, init?: RequestInit & { json?: unknown }): Promise<T> {
  const asked = epoch;
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      ...(init && 'json' in init && {
        body: JSON.stringify(init.json), headers: { 'Content-Type': 'application/json' },
      }),
      signal: init?.signal ?? AbortSignal.timeout(20_000),
    });
  } catch (error) {
    if ((error as DOMException).name !== 'AbortError') reachable.value = false;
    throw new ApiError(0, "Can't reach Likho. Check your connection and try again.");
  }
  seen(response.status, asked);
  const body = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof body?.detail === 'string' ? body.detail : `Likho answered with error ${response.status}.`;
    throw new ApiError(response.status, detail, Number(response.headers.get('Retry-After')) || 0);
  }
  if (body === null && response.status !== 204) {
    reachable.value = false;
    throw new ApiError(0, 'Something other than Likho answered. Check your Wi-Fi sign-in.');
  }
  return body as T;
}

const note = (id: string) => `/api/notes/${encodeURIComponent(id)}`;

export const api = {
  notes: (q: string, offset: number, limit = 50, abort?: AbortSignal) =>
    call<{ items: Note[] }>(`/api/notes?${new URLSearchParams({
      q, limit: String(limit), offset: String(offset), view: 'summary',
    })}`, { signal: abort }).then((r) => r.items),
  note: (id: string) => call<Note>(note(id)),
  queue: () => call<Queue>('/api/queue'),
  settings: () => call<Settings>('/api/settings'),
  saveSettings: (change: Partial<Settings>) => call<Settings>('/api/settings', { method: 'PATCH', json: change }),
  rerun: (id: string, choices: Choices) => call<Note>(`${note(id)}/rerun`, { method: 'POST', json: choices }),
  edit: (id: string, transcript: string, text: string | null, keepalive = false) =>
    call<Note>(`${note(id)}/transcripts/${transcript}`, { method: 'PATCH', json: { text }, keepalive }),
  script: (id: string, run: string, script: string) =>
    call<Note>(`${note(id)}/runs/${run}`, { method: 'PATCH', json: { script } }),
  urgency: (id: string, run: string, urgency: string) =>
    call<Note>(`${note(id)}/runs/${run}`, { method: 'PATCH', json: { urgency } }),
  cancel: (id: string, run: string) => call<Note>(`${note(id)}/runs/${run}/cancel`, { method: 'POST' }),
  remove: (id: string) => call<null>(note(id), { method: 'DELETE', keepalive: true }),
  signIn: (password: string) => call<null>('/api/session', { method: 'POST', json: { password } }),
  signOut: (all: boolean) => call<null>(`/api/session${all ? '?all=true' : ''}`, { method: 'DELETE' }),
  pushKey: () => call<{ key: string }>('/api/push/key').then((r) => r.key),
  subscribe: (subscription: PushSubscriptionJSON) =>
    call<null>('/api/push/subscriptions', { method: 'POST', json: subscription }),
  unsubscribe: (endpoint: string) =>
    call<null>('/api/push/subscriptions', { method: 'DELETE', json: { endpoint } }),
  audio: (id: string) => `${note(id)}/audio`,
  export: (id: string, kind: string, transcript: string) =>
    `${note(id)}/export/${kind}?transcript_id=${encodeURIComponent(transcript)}`,
};

/** XMLHttpRequest, because fetch cannot report upload progress. */
export const upload = (progress: (id: string, done: number) => void): Send => (item, form) =>
  new Promise((resolve, reject) => {
    const asked = epoch;
    const request = new XMLHttpRequest();
    request.open('POST', '/api/notes');
    request.responseType = 'json';
    // Give up on a stalled connection, not on a slow one.
    let stall = 0;
    const alive = () => { clearTimeout(stall); stall = window.setTimeout(() => request.abort(), 60_000); };
    alive();
    request.upload.onprogress = (e) => { alive(); progress(item.id, e.total ? e.loaded / e.total : 0); };
    request.onload = () => {
      clearTimeout(stall);
      seen(request.status, asked);
      resolve(new HttpReply(request.status, request.response, request.getResponseHeader('Date')));
    };
    request.onerror = request.onabort = () => {
      clearTimeout(stall);
      reachable.value = false;
      reject(new Error('Not sent'));
    };
    request.send(form);
  });
