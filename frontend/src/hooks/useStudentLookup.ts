"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { lookupStudent, type LookupOutcome, type LookupResponse } from "@/lib/api";

/** How long a lookup may take before the kiosk gives up and shows an error. */
export const LOOKUP_TIMEOUT_MS = 10_000;

export type LookupState =
  | { phase: "idle" }
  | { phase: "loading" }
  | { phase: "found"; response: LookupResponse }
  | { phase: "failed"; outcome: Exclude<LookupOutcome, { kind: "found" }> };

/**
 * Owns the request lifecycle so components only render state.
 *
 * Stale-response protection (the key privacy property):
 *   - every submit gets a new "generation" number;
 *   - reset() bumps the generation AND aborts the in-flight request;
 *   - a response is applied only if its generation is still current.
 * So a slow response for student A can never appear after the kiosk was reset
 * for student B, even if the abort arrived too late to cancel the network call.
 */
export function useStudentLookup() {
  const [state, setState] = useState<LookupState>({ phase: "idle" });
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);

  const cancelInFlight = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
  }, []);

  const submit = useCallback(async (studentNumber: string) => {
    if (controller.current !== null) return; // duplicate submit while loading: ignore

    const myGeneration = ++generation.current;
    const myController = new AbortController();
    controller.current = myController;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      myController.abort();
    }, LOOKUP_TIMEOUT_MS);
    setState({ phase: "loading" });

    let outcome: LookupOutcome;
    try {
      outcome = await lookupStudent(studentNumber, myController.signal);
    } catch {
      // lookupStudent only rejects on abort: either our timeout or a reset.
      if (!timedOut) return; // reset() already moved on; show nothing
      outcome = { kind: "error" };
    } finally {
      clearTimeout(timer);
      if (controller.current === myController) controller.current = null;
    }

    if (myGeneration !== generation.current) return; // stale: a newer session exists
    setState(
      outcome.kind === "found"
        ? { phase: "found", response: outcome.response }
        : { phase: "failed", outcome },
    );
  }, []);

  /** Forget everything about the current student. Safe to call at any time. */
  const reset = useCallback(() => {
    generation.current += 1;
    cancelInFlight();
    setState({ phase: "idle" });
  }, [cancelInFlight]);

  // Leaving the screen (unmount) cancels any pending request.
  useEffect(() => cancelInFlight, [cancelInFlight]);

  return { state, submit, reset };
}
