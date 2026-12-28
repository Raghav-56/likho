// Edits not yet confirmed by the server. Every keystroke is kept in the browser first.
// One save at a time per transcript, in any tab, so an older text can never land after a newer one.
import { api, reachable, type ApiError } from './api';
import { cacheGet, cachePut, keysFrom, tx } from './db';
import { keep } from './state';

interface Draft { note: string; transcript: string; text: string | null; rev?: string }

const key = (transcript: string) => `draft:${transcript}`;
/** The newest text typed in this tab. It still works when the device has no room to store it. */
const typed = new Map<string, Draft>();
const saving = new Set<string>();

export function writeDraft(note: string, transcript: string, text: string | null) {
  const draft: Draft = { note, transcript, text, rev: crypto.randomUUID() };
  typed.set(transcript, draft);
  void cachePut(key(transcript), draft).catch(() => undefined);
}
export const readDraft = async (transcript: string) => typed.get(transcript) ?? cacheGet<Draft>(key(transcript));

/** Removes a draft only if it is still the one that was saved. */
async function settle(draft: Draft) {
  if (typed.get(draft.transcript)?.rev === draft.rev) typed.delete(draft.transcript);
  await tx('cache', 'readwrite', (s) => {
    const now = s.get(key(draft.transcript));
    now.onsuccess = () => { if (now.result && now.result.rev === draft.rev) s.delete(key(draft.transcript)); };
  });
}

/** Sends the newest text, and again if more was typed meanwhile. */
export function saveDraft(transcript: string): Promise<'saved' | 'kept'> {
  return navigator.locks.request(`draft-${transcript}`, async () => {
    saving.add(transcript);
    try {
      for (;;) {
        const draft = await readDraft(transcript);
        if (!draft) return 'saved';
        try {
          keep([await api.edit(draft.note, transcript, draft.text)], true);
        } catch (error) {
          if ((error as ApiError).status !== 404) return 'kept';
        }
        await settle(draft);
      }
    } finally {
      saving.delete(transcript);
    }
  });
}

/** For a page that is closing, which cannot wait for a lock. Unconfirmed text is sent again at the next opening. */
export function saveOnLeaving(transcript: string) {
  const draft = typed.get(transcript);
  if (!draft || saving.has(transcript)) return;
  api.edit(draft.note, transcript, draft.text, true).then(() => settle(draft)).catch(() => undefined);
}

const waiting = async () => [...new Set([...typed.keys(), ...await keysFrom('draft:')])];
export const countDrafts = async () => (await waiting()).length;
export async function sendDrafts() {
  for (const id of await waiting()) if (await saveDraft(id) === 'kept' && !reachable.value) return;
}
