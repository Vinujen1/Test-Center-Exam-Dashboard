"use client";

import { useCallback, useEffect, useState } from "react";

import { useStudentLookup } from "@/hooks/useStudentLookup";

import { ExamResults } from "./ExamResults";
import { WelcomeScreen } from "./WelcomeScreen";

/**
 * Root of the kiosk. Owns the one thing both screens share: the session.
 *
 *   WelcomeScreen --submit--> useStudentLookup --found--> ExamResults
 *        ^                                                    |
 *        +------ endSession() <- 60 s idle | Back | page hidden
 *
 * endSession():
 *   1. reset() aborts any in-flight request and invalidates its response,
 *   2. clears the lookup result,
 *   3. bumps `session`, which is used as the React `key` of the visible screen,
 *      so React throws away that screen's state (typed digits, selected exam)
 *      instead of reusing it.
 * No student data is ever written to storage, the URL, or history.
 */
export function KioskApp() {
  const { state, submit, reset } = useStudentLookup();
  const [session, setSession] = useState(0);

  const endSession = useCallback(() => {
    reset();
    setSession((current) => current + 1);
  }, [reset]);

  // If the page is hidden or navigated away from (including into the browser's
  // back/forward cache), clear the session so it can never be restored later.
  // On a shared laptop "hidden" also means minimised, switched away from (Alt+Tab to
  // another tab/window), or the screen locked: the next person must see a clean screen.
  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === "hidden") endSession();
    };
    window.addEventListener("pagehide", endSession);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("pagehide", endSession);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [endSession]);

  if (state.phase === "found") {
    return <ExamResults key={session} response={state.response} onEndSession={endSession} />;
  }
  return (
    <WelcomeScreen
      key={session}
      state={state}
      onSubmit={(studentNumber) => void submit(studentNumber)}
      onEndSession={endSession}
      onClearOutcome={reset}
    />
  );
}
