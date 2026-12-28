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
export const cacheClear = () => tx('cache', 'readwrite', (s) => s.clear());
