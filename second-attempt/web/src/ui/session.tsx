import { createContext, useContext } from "react";
import type { Session } from "@/contracts";

export interface SessionState { session: Session; setSession: (s: Session) => void; refresh: () => Promise<void> }
export const SessionContext = createContext<SessionState | null>(null);

export function useSession(): SessionState {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession needs SessionContext");
  return s;
}
