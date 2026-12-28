/// <reference lib="webworker" />
import { cacheGet, cachePut } from './db';
import { flush, HttpReply, items, stage, type OutboxMessage } from './outbox';

declare const self: ServiceWorkerGlobalScope;
declare const __FILES__: string[];
declare const __VERSION__: string;

const CACHE = `likho-${__VERSION__}`;
const channel = new BroadcastChannel('likho');
const tell = (message: OutboxMessage) => channel.postMessage(message);

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(__FILES__.map((url) => new Request(url, { cache: 'reload' })));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key.startsWith('likho-') && key !== CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

async function receiveShare(request: Request): Promise<Response> {
  let result: string;
  try {
    const form = await request.formData();
    const files = form.getAll('files').filter((f): f is File => f instanceof File && !!(f.name || f.size));
    if (files.length) await stage(files.map((blob) => ({ blob, name: blob.name })), 'share');
    result = files.length ? String(files.length) : 'none';
    tell({ kind: 'changed' });
  } catch (error) {
    result = (error as DOMException)?.name === 'QuotaExceededError' ? 'full' : 'missed';
  }
  return Response.redirect(`/send?share=${result}`, 303);
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.origin !== location.origin) return;
  if (request.method === 'POST' && url.pathname === '/share') return event.respondWith(receiveShare(request));
  if (request.method !== 'GET' || /^\/(api|v1|health)(\/|$)/.test(url.pathname)) return;
  const key = request.mode === 'navigate' ? '/index.html' : url.pathname;
  event.respondWith((async () => (await (await caches.open(CACHE)).match(key)) ?? fetch(request))());
});

// Background Sync: finishes uploads after the page is closed or the phone is back online.
self.addEventListener('sync', ((event: ExtendableEvent & { tag: string }) => {
  if (event.tag !== 'outbox') return;
  event.waitUntil((async () => {
    const outcome = await flush(async (_item, form) => {
      const response = await fetch('/api/notes', { method: 'POST', body: form, credentials: 'same-origin' });
      return new HttpReply(response.status, await response.json().catch(() => null), response.headers.get('Date'));
    }, tell, true);
    if (outcome === 'offline') throw new Error('Still offline');
    if (outcome === 'signed-out') await askToSignIn();
  })());
}) as EventListener);

async function askToSignIn() {
  const open = await self.clients.matchAll({ type: 'window' });
  if (open.some((c) => c.visibilityState === 'visible') || Notification.permission !== 'granted') return;
  const count = (await items()).filter((i) => i.state === 'waiting').length;
  await self.registration.showNotification('Sign in to send your voice notes', {
    body: `${count === 1 ? '1 voice note is' : `${count} voice notes are`} still on this phone.`,
    tag: 'signin', icon: '/icon-192.png', badge: '/badge.png', data: '/',
  });
}

interface PushData { note_id?: string; run_id?: string; filename?: string; status?: string }

/** The server may deliver a message twice after an interruption. Show each run once. */
async function firstTime(run: string | undefined): Promise<boolean> {
  if (!run) return true;
  const seen = (await cacheGet<string[]>('seen-runs').catch(() => undefined)) ?? [];
  if (seen.includes(run)) return false;
  await cachePut('seen-runs', [...seen, run].slice(-200)).catch(() => undefined);
  return true;
}

self.addEventListener('push', (event) => {
  const data = (event.data?.json() ?? {}) as PushData;
  event.waitUntil((async () => {
    if (!await firstTime(data.run_id)) return;
    await self.registration.showNotification(
      data.status === 'failed' ? 'A voice note could not be written' : 'Your text is ready',
      {
        body: data.filename, tag: data.run_id ?? data.note_id, icon: '/icon-192.png', badge: '/badge.png',
        data: data.note_id ? `/n/${data.note_id}` : '/',
      },
    );
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const path: string = event.notification.data ?? '/';
  event.waitUntil((async () => {
    const [client] = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    if (!client) return void (await self.clients.openWindow(path));
    await client.focus().catch(() => undefined);
    client.postMessage({ open: path });
  })());
});
