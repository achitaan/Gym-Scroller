import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, UNAUTHORIZED_EVENT } from "@/api/client";
import type {
  CompareRequest, Comparison, Corrections, Recording, RecordingAnalysis, RecordingMeta, RepRef, Suggestion,
} from "./contracts.gen";

export { ApiError };

let csrf: string | null = null;
export const setCsrfToken = (t: string | null | undefined) => { csrf = t ?? null; };

const BASE = "/api/ghost";
const id = encodeURIComponent;

function toError(status: number, body: unknown): ApiError {
  const raw = body as { code?: string; message?: string; detail?: unknown } | null;
  const d = raw?.detail && typeof raw.detail === "object" && !Array.isArray(raw.detail) ? (raw.detail as { code?: string; message?: string }) : null;
  if (status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  return new ApiError(status, raw?.code ?? d?.code ?? `http_${status}`,
    raw?.message ?? d?.message ?? (typeof raw?.detail === "string" ? raw.detail : fallback(status)));
}
function fallback(status: number) {
  if (status === 401) return "Your session has expired. Connect again to continue.";
  if (status === 404) return "That no longer exists.";
  if (status === 409) return "This lift is still being processed. Try again shortly.";
  if (status === 413) return "That video is too large.";
  if (status === 429) return "Too many requests. Wait a minute and try again.";
  return "Something went wrong on the server. Try again in a moment.";
}
const offline = () => new ApiError(0, "offline", navigator.onLine === false
  ? "You are offline. Reconnect and try again."
  : "The server could not be reached. Check your connection and try again.");

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(BASE + path, { method, headers, credentials: "same-origin", signal, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw offline();
  }
  if (!res.ok) throw toError(res.status, await res.json().catch(() => null));
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

const analysisCache = new Map<string, Promise<RecordingAnalysis>>();

export const videoUrl = (r: string) => `${BASE}/recordings/${id(r)}/video`;
export const posterUrl = (r: string) => `${BASE}/recordings/${id(r)}/poster`;

export const ghostApi = {
  recordings: (signal?: AbortSignal) => request<Recording[]>("GET", "/recordings", undefined, signal),
  recording: (r: string, signal?: AbortSignal) => request<Recording>("GET", `/recordings/${id(r)}`, undefined, signal),
  updateMeta: (r: string, meta: RecordingMeta) => { analysisCache.delete(r); return request<Recording>("PATCH", `/recordings/${id(r)}`, meta); },
  remove: (r: string) => { analysisCache.delete(r); return request<void>("DELETE", `/recordings/${id(r)}`); },
  analysis: (r: string): Promise<RecordingAnalysis> => {
    const hit = analysisCache.get(r);
    if (hit) return hit;
    const p = request<RecordingAnalysis>("GET", `/recordings/${id(r)}/analysis`);
    analysisCache.set(r, p);
    p.catch(() => { if (analysisCache.get(r) === p) analysisCache.delete(r); });
    return p;
  },
  correct: (r: string, c: Corrections) => {
    analysisCache.delete(r);
    return request<Recording>("PUT", `/recordings/${id(r)}/corrections`, c).finally(() => analysisCache.delete(r));
  },
  suggestions: (s: RepRef, signal?: AbortSignal) => request<Suggestion[]>("GET", `/suggestions?subject=${id(s.recording_id)}&rep=${s.rep}`, undefined, signal),
  compare: (c: CompareRequest, signal?: AbortSignal) => request<Comparison>("POST", "/compare", c, signal),
  demo: () => request<Recording[]>("POST", "/demo"),
  /** Only call after the lifter ticked the consent box. */
  upload: (file: File, meta: RecordingMeta, onProgress: (share: number) => void, signal?: AbortSignal) =>
    new Promise<Recording>((resolve, reject) => {
      const form = new FormData();
      form.set("file", file); form.set("meta", JSON.stringify(meta)); form.set("consent", "true");
      const x = new XMLHttpRequest();
      x.open("POST", `${BASE}/recordings`);
      x.withCredentials = true; x.responseType = "json";
      x.setRequestHeader("Accept", "application/json");
      if (csrf) x.setRequestHeader("X-CSRF-Token", csrf);
      x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      x.onload = () => (x.status >= 200 && x.status < 300 ? resolve(x.response as Recording) : reject(toError(x.status, x.response)));
      x.onerror = () => reject(offline());
      x.onabort = () => reject(new DOMException("Aborted", "AbortError"));
      signal?.addEventListener("abort", () => x.abort());
      x.send(form);
    }),
};

export const settled = (r: Recording) => r.status !== "queued" && r.status !== "processing";
export const usable = (r: Recording) => (r.status === "ready" || r.status === "needs_review") && (r.reps ?? 0) > 0;

/** Repeats `load` while `active(result)`; waits while the tab is hidden. */
export function usePoll<T>(load: (signal: AbortSignal) => Promise<T>, active: (v: T) => boolean, everyMs = 1200) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [turn, setTurn] = useState(0);
  const fns = useRef({ load, active });
  fns.current = { load, active };
  useEffect(() => {
    const ctl = new AbortController();
    let timer = 0, waiting = false;
    const run = async () => {
      waiting = false;
      let again = false;
      try {
        const v = await fns.current.load(ctl.signal);
        if (ctl.signal.aborted) return;
        setData(v); setError(null); again = fns.current.active(v);
      } catch (e) {
        if (ctl.signal.aborted) return;
        setError(e instanceof ApiError ? e : new ApiError(0, "unknown", "Something went wrong. Try again."));
      }
      if (again) { if (document.hidden) waiting = true; else timer = window.setTimeout(run, everyMs); }
    };
    const wake = () => { if (!document.hidden && waiting) void run(); };
    document.addEventListener("visibilitychange", wake);
    void run();
    return () => { ctl.abort(); clearTimeout(timer); document.removeEventListener("visibilitychange", wake); };
  }, [turn, everyMs]);
  return { data, error, reload: useCallback(() => setTurn((n) => n + 1), []), setData };
}

export const message = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong. Try again.");
