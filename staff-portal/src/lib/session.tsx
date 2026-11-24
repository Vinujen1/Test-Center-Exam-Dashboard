"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { ApiError, api, setCsrfToken, type Session } from "./api";

export type SessionState =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "not-configured"; message: string }
  | { status: "error"; message: string }
  | { status: "signed-in"; session: Session };

type Ctx = { state: SessionState; refresh: () => Promise<void>; signOut: () => Promise<void> };
const SessionContext = createContext<Ctx | null>(null);

/**
 * Loads "who am I" from the server. The UI uses `permissions` only to decide what to
 * SHOW; the server re-checks every request, so hiding a button is never the security.
 */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<SessionState>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      const session = await api.session();
      setCsrfToken(session.csrf_token);
      setState({ status: "signed-in", session });
    } catch (error) {
      setCsrfToken(null);
      if (error instanceof ApiError && error.status === 401) setState({ status: "signed-out" });
      else if (error instanceof ApiError && error.status === 503)
        setState({ status: "not-configured", message: error.message });
      else
        setState({
          status: "error",
          message: error instanceof Error ? error.message : "Unknown error",
        });
    }
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api.logout();
    } finally {
      setCsrfToken(null);
      setState({ status: "signed-out" });
    }
  }, []);

  useEffect(() => {
    // Initial load from the server; setState happens after the await.
    void (async () => {
      await refresh();
    })();
  }, [refresh]);

  return (
    <SessionContext.Provider value={{ state, refresh, signOut }}>{children}</SessionContext.Provider>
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
