import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ApiError } from "./client";

interface Entry { data?: unknown; error?: ApiError; loading: boolean; at: number; token: number }
const EMPTY: Entry = { loading: false, at: 0, token: 0 };
const STALE_MS = 30_000;
const cache = new Map<string, Entry>();
const listeners = new Set<() => void>();
const put = (key: string, e: Entry) => {
  cache.set(key, e);
  listeners.forEach((l) => l());
};
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};

const toApiError = (e: unknown) => (e instanceof ApiError ? e : new ApiError(0, "unexpected", "Something went wrong. Try again."));

async function load(key: string, fetcher: () => Promise<unknown>) {
  const token = (cache.get(key)?.token ?? 0) + 1;
  put(key, { ...(cache.get(key) ?? EMPTY), loading: true, token });
  try {
    const data = await fetcher();
    if (cache.get(key)?.token === token) put(key, { data, loading: false, at: Date.now(), token });
  } catch (e) {
    const prev = cache.get(key);
    if (prev?.token === token) put(key, { ...prev, error: toApiError(e), loading: false, at: Date.now() });
  }
}

/** Mark cached answers old after a write. Mounted screens refetch while keeping what they show. */
export function invalidate(...keys: string[]) {
  for (const [k, e] of cache) if (keys.length === 0 || keys.some((p) => k.startsWith(p))) cache.set(k, { ...e, at: 0, loading: false, token: e.token + 1 });
  window.dispatchEvent(new Event("sa:invalidate"));
}
export function forgetAll() {
  cache.clear();
  listeners.forEach((l) => l());
}

export function useResource<T>(key: string, fetcher: () => Promise<T>) {
  const entry = useSyncExternalStore(subscribe, () => cache.get(key) ?? EMPTY);
  const [bump, setBump] = useState(0);
  useEffect(() => {
    const onInvalidate = () => setBump((n) => n + 1);
    window.addEventListener("sa:invalidate", onInvalidate);
    return () => window.removeEventListener("sa:invalidate", onInvalidate);
  }, []);
  useEffect(() => {
    const e = cache.get(key);
    if (!e || Date.now() - e.at > STALE_MS) if (!e?.loading) void load(key, fetcher);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- key identifies the fetcher
  }, [key, bump]);
  const reload = useCallback(() => void load(key, fetcher), [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return { data: entry.data as T | undefined, error: entry.error, loading: entry.loading, reload };
}

/** One in-flight action with its error, for buttons. */
export function useAction<A extends unknown[], R>(fn: (...args: A) => Promise<R>) {
  const [state, setState] = useState<{ busy: boolean; error: ApiError | null }>({ busy: false, error: null });
  const run = async (...args: A): Promise<R | undefined> => {
    setState({ busy: true, error: null });
    try {
      const r = await fn(...args);
      setState({ busy: false, error: null });
      return r;
    } catch (e) {
      setState({ busy: false, error: toApiError(e) });
      return undefined;
    }
  };
  return { ...state, run };
}
