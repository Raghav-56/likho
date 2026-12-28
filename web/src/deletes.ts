// Delete with a few seconds to undo it. See ADR 0013.
// A waiting delete is stored, because Android can close the app before anything is sent.
// The tab that offers Undo holds a lock, so no other tab finishes the delete early.
import { api, type ApiError } from './api';
import { cachePut, cancelDelete, DELETES, deleteKey, keysFrom, tx } from './db';
import { changed, complain, forget, hidden, say, toast } from './state';
import type { Note } from './types';

/** Notes whose delete can still be undone in this tab. Call with true to go on, false to take it back. */
const undoable = new Map<string, (goOn: boolean) => void>();
const running = new Set<Promise<unknown>>();

export async function readHidden() {
  hidden.value = new Set([...undoable.keys(), ...await keysFrom('delete:')]);
}

export function deleteNote({ id }: Note) {
  if (undoable.has(id)) return;
  let decide!: (goOn: boolean) => void;
  const decided = new Promise<boolean>((resolve) => { decide = resolve; });
  const offer = say('Deleted', 'Undo', () => undoable.get(id)?.(false));
  const timer = setTimeout(() => undoable.get(id)?.(true), 8000);
  undoable.set(id, (goOn) => {
    clearTimeout(timer);
    undoable.delete(id);
    if (toast.value === offer) toast.value = null; // from here on Undo would do nothing
    decide(goOn);
  });
  hidden.value = new Set(hidden.value).add(id);
  const work = navigator.locks.request(`delete-${id}`, async () => {
    await cachePut(deleteKey(id), 1);
    changed();
    if (await decided) await commit(id); else await cancelDelete(id);
  }).catch((error) => { undoable.get(id)?.(false); complain(error); }).then(async () => {
    running.delete(work);
    await readHidden();
    changed();
  });
  running.add(work);
}

/** Never at the same time as an upload: the same audio sent again must be able to cancel this first. */
const commit = (id: string) => navigator.locks.request(DELETES, async () => {
  if (!(await keysFrom('delete:')).includes(id)) return;
  try {
    await api.remove(id);
  } catch (error) {
    // Still stored, so the note stays hidden and this is tried again on the next connection.
    if ((error as ApiError).status !== 404) return;
  }
  forget(id);
  await cancelDelete(id);
});

/** The person sent this audio again, so its note stays. */
export function keepAfterAll(id: string) {
  undoable.get(id)?.(false);
  void readHidden();
}

const goOn = () => { for (const decide of [...undoable.values()]) decide(true); };
addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') goOn(); });

/** Sends deletes that were stored but never confirmed, except those another tab can still undo. */
export async function finishDeletes(now = false) {
  if (now) { goOn(); await Promise.all(running); }
  const ids = await keysFrom('delete:');
  if (!ids.length) return;
  await Promise.all(ids.map((id) =>
    navigator.locks.request(`delete-${id}`, { ifAvailable: true }, async (lock) => { if (lock) await commit(id); })));
  await readHidden();
}

export async function adoptOldDeletes() {
  const old: string[] = JSON.parse(localStorage.getItem('deleting') ?? '[]');
  if (old.length) await tx('cache', 'readwrite', (s) => { for (const id of old) s.put(1, deleteKey(id)); });
  localStorage.removeItem('deleting');
}
