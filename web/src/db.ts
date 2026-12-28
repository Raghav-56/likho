// IndexedDB, shared by the page and the service worker.

let opening: Promise<IDBDatabase> | undefined;

function open(): Promise<IDBDatabase> {
  opening ??= new Promise((resolve, reject) => {
    const request = indexedDB.open('likho', 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      db.createObjectStore('outbox', { keyPath: 'id' });
      db.createObjectStore('chunks', { autoIncrement: true }).createIndex('recording', 'recording');
      db.createObjectStore('cache');
    };
    request.onsuccess = () => {
      const db = request.result;
      const forget = () => { opening = undefined; };
      db.onclose = forget;
      db.onversionchange = () => { db.close(); forget(); };
      resolve(db);
    };
    request.onerror = () => { opening = undefined; reject(request.error); };
  });
  return opening;
}

export type StoreName = 'outbox' | 'chunks' | 'cache';

/** Runs one transaction and resolves after it has been written, not merely requested. */
export async function tx<T>(
  store: StoreName, mode: IDBTransactionMode, work: (s: IDBObjectStore) => IDBRequest<T> | void,
): Promise<T> {
  const db = await open();
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode, { durability: mode === 'readwrite' ? 'strict' : 'default' });
    const request = work(t.objectStore(store));
    t.oncomplete = () => resolve(request?.result as T);
    t.onabort = t.onerror = () => reject(t.error ?? request?.error);
  });
}

export const cacheGet = <T>(key: string) => tx<T | undefined>('cache', 'readonly', (s) => s.get(key));
export const cachePut = (key: string, value: unknown) => tx('cache', 'readwrite', (s) => s.put(value, key));

/** The rest of every cache key that starts with this. */
export const keysFrom = async (prefix: string) =>
  (await tx('cache', 'readonly', (s) => s.getAllKeys(IDBKeyRange.bound(prefix, `${prefix}\uffff`))))
    .map((k) => String(k).slice(prefix.length));

// ---- text saved for reading offline

/** Removes it and remembers that nobody is signed in. Unsent audio, unsaved edits and waiting deletes stay. */
export const purge = () => tx('cache', 'readwrite', (s) => { s.delete('notes'); s.put(true, 'signed-out'); });
export const wasSignedOut = async () => !!await cacheGet('signed-out');
export const signedInAgain = () => tx('cache', 'readwrite', (s) => s.delete('signed-out'));
/** Refused after a sign-out in any tab, also when that happened a moment ago. */
export const saveNotes = (value: unknown) => tx('cache', 'readwrite', (s) => {
  const out = s.get('signed-out');
  out.onsuccess = () => { if (!out.result) s.put(value, 'notes'); };
});

// ---- deletes that are not confirmed yet

/** The name of the lock that keeps deletes and uploads apart. */
export const DELETES = 'likho-deletes';
export const deleteKey = (note: string) => `delete:${note}`;
export const cancelDelete = (note: string) => tx('cache', 'readwrite', (s) => s.delete(deleteKey(note)));
