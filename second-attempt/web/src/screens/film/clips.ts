/** Clips stay on this device: in memory for this visit, in IndexedDB for the next one. Never uploaded. */
const memory = new Map<string, Blob>();
const STORE = "clips";

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("second-attempt", 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function run<T>(mode: IDBTransactionMode, op: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = op(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

/** Resolves false when the browser would not store it; the clip still plays until the page is closed. */
export async function saveClip(id: string, clip: Blob): Promise<boolean> {
  memory.set(id, clip);
  return run("readwrite", (s) => s.put(clip, id)).then(() => true, () => false);
}

export async function loadClip(id: string): Promise<Blob | null> {
  return memory.get(id) ?? (await run<Blob | undefined>("readonly", (s) => s.get(id)).catch(() => undefined)) ?? null;
}

export async function deleteAllClips(): Promise<void> {
  memory.clear();
  await run("readwrite", (s) => s.clear()).catch(() => undefined);
}

export async function deleteClip(id: string): Promise<void> {
  memory.delete(id);
  await run("readwrite", (s) => s.delete(id)).catch(() => undefined);
}
