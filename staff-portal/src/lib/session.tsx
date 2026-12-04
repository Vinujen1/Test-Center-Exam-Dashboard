"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  ApiError,
  api,
  isMicrosoftSignOutUrl,
  setCsrfToken,
  setSessionListener,
  type Session,
} from "./api";

export type SessionState =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "expired" } // was signed in; the session ended (idle, 8 h limit, or server 401)
  | { status: "not-configured"; message: string }
  | { status: "error"; message: string }
  | { status: "signed-in"; session: Session };

/**
 * A LOCAL estimate of the server's deadlines (epoch ms), used only to warn the user in
 * time. It errs early, never late. The server enforces the real limits on every request.
 */
export type SessionTiming = {
  idleDeadline: number;
  absoluteDeadline: number;
  idleTimeoutMs: number;
};

type Ctx = {
  state: SessionState;
  timing: SessionTiming | null;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
  /** "Stay signed in": one authenticated request, which refreshes the IDLE deadline only. */
  staySignedIn: () => Promise<void>;
  /** The local idle estimate ran out: end the server session too, then show sign-in. */
  expire: () => Promise<void>;
};
const SessionContext = createContext<Ctx | null>(null);

function timingFrom(session: Session, sentAt: number): SessionTiming | null {
  const { idle_timeout_seconds, idle_expires_in_seconds, expires_in_seconds } = session;
  if (idle_timeout_seconds == null || idle_expires_in_seconds == null || expires_in_seconds == null)
    return null; // not a cookie session: nothing to count down
  return {
    idleDeadline: sentAt + idle_expires_in_seconds * 1000,
    absoluteDeadline: sentAt + expires_in_seconds * 1000,
    idleTimeoutMs: idle_timeout_seconds * 1000,
  };
}

/**
 * Loads "who am I" from the server. The UI uses `permissions` only to decide what to
 * SHOW; the server re-checks every request, so hiding a button is never the security.
 *
 * Ending a session (expiry, any 401, sign-out) drops the CSRF token and the session from
 * memory. Every protected screen renders inside PortalShell only while signed in, so its
 * data (drafts, reports, versions) is unmounted and discarded with it.
 */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setStateRaw] = useState<SessionState>({ status: "loading" });
  const [timing, setTiming] = useState<SessionTiming | null>(null);
  const statusRef = useRef<SessionState["status"]>("loading");
  const expiring = useRef(false);

  const setState = useCallback((next: SessionState) => {
    statusRef.current = next.status;
    setStateRaw(next);
  }, []);

  const end = useCallback(
    (status: "signed-out" | "expired") => {
      setCsrfToken(null);
      setTiming(null);
      setState({ status });
    },
    [setState],
  );

  const load = useCallback(async () => {
    const sentAt = Date.now();
    const session = await api.session();
    setCsrfToken(session.csrf_token);
    setTiming(timingFrom(session, sentAt));
    expiring.current = false;
    setState({ status: "signed-in", session });
  }, [setState]);

  const refresh = useCallback(async () => {
    try {
      await load();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        // Keep "expired" (set by the listener) so the sign-in page can say why.
        if (statusRef.current !== "expired") end("signed-out");
      } else if (error instanceof ApiError && error.status === 503) {
        setCsrfToken(null);
        setState({ status: "not-configured", message: error.message });
      } else {
        setCsrfToken(null);
        setState({
          status: "error",
          message: error instanceof Error ? error.message : "Unknown error",
        });
      }
    }
  }, [load, end, setState]);

  const staySignedIn = useCallback(async () => {
    // A 401 here is handled by the listener (-> expired); other errors reach the caller.
    await load();
  }, [load]);

  const signOut = useCallback(async () => {
    let signOutUrl: string | null = null;
    try {
      signOutUrl = (await api.logout())?.sign_out_url ?? null;
    } finally {
      end("signed-out");
    }
    // Microsoft sign-in: also sign this shared browser out of Microsoft.
    if (signOutUrl && isMicrosoftSignOutUrl(signOutUrl)) window.location.assign(signOutUrl);
  }, [end]);

  const expire = useCallback(async () => {
    if (expiring.current) return;
    expiring.current = true;
    try {
      await api.logout(); // the server may already have ended it (401): that is fine
    } catch {
      // best effort; the server enforces the deadline regardless
    } finally {
      end("expired");
    }
  }, [end]);

  useEffect(() => {
    setSessionListener({
      onUnauthorized: () => {
        if (statusRef.current === "signed-in") end("expired");
      },
      onActivity: (sentAt) => {
        if (statusRef.current !== "signed-in") return;
        setTiming((t) =>
          t && { ...t, idleDeadline: Math.min(sentAt + t.idleTimeoutMs, t.absoluteDeadline) },
        );
      },
    });
    return () => setSessionListener(null);
  }, [end]);

  useEffect(() => {
    // Initial load from the server; setState happens after the await.
    void (async () => {
      await refresh();
    })();
  }, [refresh]);

  return (
    <SessionContext.Provider value={{ state, timing, refresh, signOut, staySignedIn, expire }}>
      {children}
    </SessionContext.Provider>
  );
}

export function useSession(): Ctx {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}

export function can(state: SessionState, permission: string): boolean {
  return state.status === "signed-in" && state.session.permissions.includes(permission);
}
