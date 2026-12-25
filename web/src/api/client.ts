import type {
  AiDecision, AiOverview, AiRedirect, AiRequest, AnalyseRequest, ApiError as ApiErrorBody, Call, CallBoard, CallReplay, CoachBrief, E1RMPoint, ExerciseTemplate, Experiment, Lift,
  LiftProgress, MeetPlan, MeetRequest, Routine, RoutineChange, RoutineProposal, Session, SetAnalysis, SimilarSet, SyncResult, UnitSystem, Workout,
} from "@/contracts";

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

/** Fired when the server no longer knows the session. App listens and returns to Welcome. */
export const UNAUTHORIZED_EVENT = "sa:unauthorized";

let csrf: string | null = null;
/** How often a full server is asked again before the user hears of it, about every six seconds. */
const BUSY_RETRIES = 7;

async function request<T>(method: string, path: string, body?: unknown, retried = false, waited = 0): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
  const form = body instanceof FormData;
  if (body !== undefined && !form) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method, headers, credentials: "same-origin",
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "offline", navigator.onLine === false
      ? "You are offline. Reconnect and try again."
      : "The server could not be reached. Check your connection and try again.");
  }
  if (!res.ok) {
    const raw = (await res.json().catch(() => null)) as (Partial<ApiErrorBody> & { detail?: unknown }) | null;
    const detail = raw?.detail && typeof raw.detail === "object" && !Array.isArray(raw.detail) ? (raw.detail as Partial<ApiErrorBody>) : null;
    const code = raw?.code ?? detail?.code ?? `http_${res.status}`;
    const message = raw?.message ?? detail?.message ?? (typeof raw?.detail === "string" ? raw.detail : fallbackMessage(res.status));
    if (code === "csrf" && !retried) { // another tab signed in again; the write was refused, so repeating it is safe
      keepCsrf(await request<Session>("GET", "/session"));
      return request<T>(method, path, body, true, waited);
    }
    if (code === "busy" && waited < BUSY_RETRIES) { // turned away before it was read; not all at the same moment again
      await new Promise((go) => setTimeout(go, 4000 + 4000 * Math.random()));
      return request<T>(method, path, body, retried, waited + 1);
    }
    if (res.status === 401 && path !== "/session") window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    throw new ApiError(res.status, code, message);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function fallbackMessage(status: number): string {
  if (status === 401) return "Your session has expired. Connect again to continue.";
  if (status === 404) return "That no longer exists.";
  if (status === 409) return "This changed somewhere else. Reload and look again.";
  if (status === 429) return "Too many requests. Wait a minute and try again.";
  return "Something went wrong on the server. Try again in a moment.";
}

const keepCsrf = (s: Session) => {
  csrf = s.csrf_token ?? null;
  return s;
};
const id = encodeURIComponent;
const get = <T>(p: string) => request<T>("GET", p);
const post = <T>(p: string, body?: unknown) => request<T>("POST", p, body);

export const hevyStartUrl = (measurements: boolean) => `/api/auth/hevy/start?measurements=${measurements ? 1 : 0}`;
export const exportUrl = "/api/me/export";

export const api = {
  session: () => get<Session>("/session").then(keepCsrf),
  demo: () => post<Session>("/auth/demo").then(keepCsrf),
  logout: () => post<void>("/auth/logout"),
  disconnect: () => post<void>("/auth/disconnect"),
  setUnits: (units: UnitSystem) => request<Session>("PATCH", "/me", { units }).then(keepCsrf),
  stopBodyWeight: () => request<Session>("PATCH", "/me", { body_measurements_consent: false }).then(keepCsrf),
  sync: () => post<SyncResult>("/sync"),
  workouts: (limit = 30, before?: string) => get<Workout[]>(`/workouts?limit=${limit}${before ? `&before=${id(before)}` : ""}`),
  templates: () => get<ExerciseTemplate[]>("/templates"),
  exerciseHistory: (templateId: string) => get<E1RMPoint[]>(`/exercise-history/${id(templateId)}`),
  routines: () => get<Routine[]>("/routines"),
  progress: () => get<LiftProgress[]>("/progress"),
  coach: () => get<CoachBrief>("/coach"),
  similar: (lift: Lift, loadKg: number, reps: number) => get<SimilarSet[]>(`/similar?lift=${lift}&load_kg=${loadKg}&reps=${reps}`),
  analyse: (req: AnalyseRequest) => post<SetAnalysis>("/analyses", req),
  analyses: () => get<SetAnalysis[]>("/analyses"),
  analysis: (analysisId: string) => get<SetAnalysis>(`/analyses/${id(analysisId)}`),
  deleteAnalysis: (analysisId: string) => request<void>("DELETE", `/analyses/${id(analysisId)}`),
  experimentFromAnalysis: (analysisId: string) => post<Experiment>(`/analyses/${id(analysisId)}/experiment`),
  experiments: () => get<Experiment[]>("/experiments"),
  saveExperiment: (draft: Experiment) => post<Experiment>("/experiments", draft),
  startExperiment: (experimentId: string) => post<Experiment>(`/experiments/${id(experimentId)}/start`),
  abandonExperiment: (experimentId: string) => post<Experiment>(`/experiments/${id(experimentId)}/abandon`),
  concludeExperiment: (experimentId: string) => post<Experiment>(`/experiments/${id(experimentId)}/conclude`),
  propose: (body: { routine_id: string; changes: RoutineChange[]; reason: string; experiment_id?: string }) => post<RoutineProposal>("/proposals", body),
  proposals: () => get<RoutineProposal[]>("/proposals"),
  applyProposal: (proposalId: string) => post<RoutineProposal>(`/proposals/${id(proposalId)}/apply`),
  rejectProposal: (proposalId: string) => post<RoutineProposal>(`/proposals/${id(proposalId)}/reject`),
  planMeet: (req: MeetRequest) => post<MeetPlan>("/meet/plan", req),
  calls: () => get<CallBoard>("/calls"),
  replayCalls: () => get<CallReplay>("/calls/replay"),
  makeCall: (set: { lift: Lift; weight_kg: number; reps: number }) => post<Call>("/calls", set),
  giveNumber: (callId: string, chance: number) => post<Call>(`/calls/${id(callId)}/number`, { p_make: chance }),
  dropCall: (callId: string) => post<Call>(`/calls/${id(callId)}/drop`),
  ai: () => get<AiOverview>("/ai"),
  aiRequest: (requestId: string) => get<AiRequest>(`/ai/requests/${id(requestId)}`),
  approveAi: (requestId: string, decision: AiDecision) => post<AiRedirect>(`/ai/requests/${id(requestId)}/approve`, decision),
  denyAi: (requestId: string) => post<AiRedirect>(`/ai/requests/${id(requestId)}/deny`),
  disconnectAi: (connectionId: string) => request<void>("DELETE", `/ai/connections/${id(connectionId)}`),
  deleteNote: (noteId: string) => request<void>("DELETE", `/ai/notes/${id(noteId)}`),
};
