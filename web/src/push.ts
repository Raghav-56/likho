import { signal } from '@preact/signals';
import { api } from './api';

export type PushState = 'on' | 'off' | 'blocked' | 'unsupported' | 'install';
export const push = signal<PushState>('off');

const ios = /iPhone|iPad/.test(navigator.userAgent);

export async function readPush() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    push.value = ios ? 'install' : 'unsupported';
    return;
  }
  if (Notification.permission === 'denied') { push.value = 'blocked'; return; }
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = await registration?.pushManager.getSubscription();
  push.value = subscription && Notification.permission === 'granted' ? 'on' : 'off';
}

function keyBytes(key: string) {
  const raw = atob(key.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export async function turnOn() {
  // The prompt must follow the tap directly, so it comes before any request.
  if (await Notification.requestPermission() !== 'granted') { await readPush(); return; }
  const registration = await navigator.serviceWorker.ready;
  const key = keyBytes(await api.pushKey());
  let subscription = await registration.pushManager.getSubscription();
  const old = subscription?.options.applicationServerKey;
  if (subscription && old && String(new Uint8Array(old)) !== String(key)) {
    await subscription.unsubscribe();
    subscription = null;
  }
  subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await api.subscribe(subscription.toJSON());
  await readPush();
}

/** Signing out ends the server's side of the subscription. If this browser still has its own, register it again. */
export async function renewPush() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || Notification.permission !== 'granted') return;
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = await registration?.pushManager.getSubscription();
  if (subscription) await api.subscribe(subscription.toJSON());
}

export async function turnOff() {
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = await registration?.pushManager.getSubscription();
  if (subscription) {
    await api.unsubscribe(subscription.endpoint).catch(() => undefined);
    await subscription.unsubscribe();
  }
  await readPush();
}
