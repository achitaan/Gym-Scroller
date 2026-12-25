import { lazy, type ReactNode, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, UNAUTHORIZED_EVENT } from "@/api/client";
import { forgetAll } from "@/api/resource";
import type { Lift, Session } from "@/contracts";
import { AccountScreen } from "@/screens/Account";
import { CoachScreen } from "@/screens/Coach";
import { ConnectAiScreen } from "@/screens/ConnectAi";
import { LiftScreen } from "@/screens/Lift";
import { PlatformScreen } from "@/screens/Platform";
import { PrivacyScreen, TermsScreen } from "@/screens/Legal";
import { SyncScreen } from "@/screens/Sync";
import { ExperimentScreen, TestsScreen } from "@/screens/Tests";
import { TodayScreen } from "@/screens/Today";
import { WelcomeScreen } from "@/screens/Welcome";
import { Button, Chip, Icon, type IconName, Link, navigate, Notice, Page, Spinner, ToastProvider, usePath } from "@/ui";
import { ErrorBoundary } from "@/ui/ErrorBoundary";
import { SessionContext } from "@/ui/session";
import { setUnitSystem } from "@/ui/units";
import { LIFT_NAME, LIFTS } from "@/ui/words";

const FilmScreen = lazy(() => import("@/screens/film").then((m) => ({ default: m.FilmScreen })));
const AnalysisScreen = lazy(() => import("@/screens/film").then((m) => ({ default: m.AnalysisScreen })));
const CallsScreen = lazy(() => import("@/screens/calls/CallsScreen"));

const NAV: { href: string; label: string; icon: IconName; owns: string[] }[] = [
  { href: "/", label: "Today", icon: "today", owns: ["/lift", "/calls"] },
  { href: "/film", label: "Film", icon: "film", owns: ["/film"] },
  { href: "/tests", label: "Tests", icon: "tests", owns: ["/tests"] },
  { href: "/coach", label: "Coach", icon: "coach", owns: ["/coach"] },
  { href: "/platform", label: "Platform", icon: "platform", owns: ["/platform"] },
];

/** A mangled link must lead to "nothing at this address", not to a blank page. */
function decode(part: string): string {
  try { return decodeURIComponent(part); } catch { return part; }
}

/** An AI app sends the lifter here to ask for access. It works before sign-in, and returns here after signing in with Hevy. */
const CONSENT = "/connect-ai";

function route(path: string): { title: string; view: ReactNode } {
  const [head = "", arg] = path.split("/").filter(Boolean).map(decode);
  if (!head) return { title: "Today", view: <TodayScreen /> };
  if (head === "film") return arg ? { title: "Filmed set", view: <AnalysisScreen id={arg} /> } : { title: "Film", view: <FilmScreen /> };
  if (head === "lift" && LIFTS.includes(arg as Lift)) return { title: LIFT_NAME[arg as Lift], view: <LiftScreen lift={arg as Lift} /> };
  if (head === "calls") return { title: "Calls", view: <CallsScreen /> };
  if (head === "tests") return arg ? { title: "Test", view: <ExperimentScreen id={arg} /> } : { title: "Tests", view: <TestsScreen /> };
  if (head === "coach") return { title: "Coach", view: <CoachScreen /> };
  if (head === "platform") return { title: "Platform", view: <PlatformScreen /> };
  if (head === "account") return { title: "Account", view: <AccountScreen /> };
  if (head === "sync") return { title: "Reading your log", view: <SyncScreen /> };
  return { title: "Not found", view: <NotFound /> };
}

export function App() {
  return <ToastProvider><Shell /></ToastProvider>;
}

function Shell() {
  const path = usePath();
  const [session, setRaw] = useState<Session | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [expired, setExpired] = useState(false);

  const setSession = useCallback((s: Session) => {
    setUnitSystem(s.units ?? "metric");
    setRaw(s);
    if (s.authenticated) setExpired(false);
  }, []);
  const refresh = useCallback(async () => {
    try {
      setSession(await api.session());
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unexpected", "Something went wrong."));
    }
  }, [setSession]);

  useEffect(() => {
    if (location.pathname !== CONSENT && new URLSearchParams(location.search).get("connected") === "1") navigate("/sync", { replace: true });
    void refresh();
    const onUnauthorized = () => {
      forgetAll();
      setExpired(true);
      void refresh();
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [refresh]);

  const legal = path === "/privacy" || path === "/terms";
  const consent = path === CONSENT;
  const signedIn = !!session?.authenticated;
  const tabs = signedIn && !consent;
  const current = route(path);
  const title = path === "/privacy" ? "Privacy" : path === "/terms" ? "Terms" : consent ? "Connect an AI app" : signedIn ? current.title : null;
  useEffect(() => {
    document.title = title ? `${title} · Second Attempt` : "Second Attempt";
  }, [title]);

  const context = useMemo(() => (session ? { session, setSession, refresh } : null), [session, setSession, refresh]);

  let body: ReactNode;
  if (legal) body = path === "/privacy" ? <PrivacyScreen /> : <TermsScreen />;
  else if (!session) {
    body = error ? (
      <Page><Notice tone="error" title="Second Attempt could not start" actions={<Button size="sm" onClick={() => void refresh()}>Try again</Button>}>{error.message}</Notice></Page>
    ) : <div className="boot"><Spinner label="Opening" /></div>;
  } else if (consent) body = <ConnectAiScreen />;
  else if (!signedIn) body = <WelcomeScreen expired={expired} />;
  else body = current.view;

  return (
    <SessionContext.Provider value={context}>
      <a className="skip" href="#main">Skip to content</a>
      <div className={tabs ? "shell with-nav" : "shell"}>
        <header className="topbar">
          <Link href="/" className="brand"><Mark /><span>Second Attempt</span></Link>
          {tabs && (
            <nav className="nav" aria-label="Main">
              {NAV.map((n) => {
                const active = path === n.href || n.owns.some((p) => path === p || path.startsWith(`${p}/`));
                return <Link key={n.href} href={n.href} aria-current={active ? "page" : undefined}><Icon name={n.icon} /><span>{n.label}</span></Link>;
              })}
            </nav>
          )}
          <div className="topbar-end">
            {signedIn && session?.is_demo && <Chip title="Every workout and video measurement on this account was generated by a program">Synthetic data</Chip>}
            {tabs && <Link href="/account" className="icon-btn" aria-label="Account" title="Account" aria-current={path === "/account" ? "page" : undefined}><Icon name="account" /></Link>}
          </div>
        </header>
        <main id="main" tabIndex={-1}>
          <ErrorBoundary key={path}><Suspense fallback={<div className="boot"><Spinner label="Loading" /></div>}>{body}</Suspense></ErrorBoundary>
        </main>
        <footer className="foot">
          <p>Independent companion for Hevy. Not made or endorsed by Hevy.</p>
          <p><Link href="/privacy">Privacy</Link><Link href="/terms">Terms</Link></p>
        </footer>
      </div>
    </SessionContext.Provider>
  );
}

function Mark() {
  return (
    <svg width="46" height="20" viewBox="0 0 46 20" aria-hidden="true">
      <circle cx="6" cy="10" r="4.500" fill="var(--miss)" />
      <circle cx="22" cy="10" r="7.500" fill="var(--ink)" />
      <circle cx="38" cy="10" r="4" fill="none" stroke="var(--rule-strong)" strokeWidth="2" />
    </svg>
  );
}

function NotFound() {
  return (
    <Page title="There is nothing at this address">
      <p className="muted">The link may be old, or the set or test it pointed to was deleted.</p>
      <p style={{ marginTop: 16 }}><Link href="/">Go to Today</Link></p>
    </Page>
  );
}
