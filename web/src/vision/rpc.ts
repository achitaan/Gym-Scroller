/** Minimal request/response over a module worker. Requests are answered in order. */
type Reply = { id: number; ok: true; value: unknown } | { id: number; ok: false; error: string };

export class WorkerClient {
  private next = 0;
  private stopped: Error | null = null;
  private readonly waiting = new Map<number, { resolve: (v: never) => void; reject: (e: Error) => void }>();

  constructor(private readonly worker: Worker) {
    worker.onmessage = (e: MessageEvent<Reply>) => {
      const w = this.waiting.get(e.data.id);
      this.waiting.delete(e.data.id);
      if (e.data.ok) w?.resolve(e.data.value as never);
      else w?.reject(new Error(e.data.error));
    };
    // A script that did not load gives an event without a message.
    worker.onerror = (e) => this.fail(new Error(e.message || "Part of the app could not be loaded. Check your connection and reload the page."));
  }

  call<T>(message: object, transfer: Transferable[] = []): Promise<T> {
    if (this.stopped) return Promise.reject(this.stopped);
    const id = this.next++;
    return new Promise<T>((resolve, reject) => {
      this.waiting.set(id, { resolve, reject });
      this.worker.postMessage({ ...message, id }, transfer);
    });
  }

  close() {
    this.worker.terminate();
    this.fail(new DOMException("Tracking was cancelled", "AbortError"));
  }

  private fail(error: Error) {
    this.stopped = error;
    for (const w of this.waiting.values()) w.reject(error);
    this.waiting.clear();
  }
}

export function serve<M extends { id: number }>(handle: (m: M) => unknown) {
  const scope = self as unknown as DedicatedWorkerGlobalScope;
  let queue = Promise.resolve();
  scope.onmessage = (e: MessageEvent<M>) => {
    queue = queue.then(async () => {
      try {
        scope.postMessage({ id: e.data.id, ok: true, value: await handle(e.data) });
      } catch (err) {
        scope.postMessage({ id: e.data.id, ok: false, error: err instanceof Error ? err.message : String(err) });
      }
    });
  };
}
