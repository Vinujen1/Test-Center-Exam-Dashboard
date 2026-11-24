"use client";

import {
  INCOMPLETE_NUMBER,
  INVALID_NUMBER,
  LOOKING_UP,
  NETWORK_ERROR,
  NOT_FOUND,
  UNAVAILABLE,
  rateLimited,
} from "@/lib/copy";
import type { LookupState } from "@/hooks/useStudentLookup";

import { AlertIcon } from "./icons";

export const LOOKUP_ERROR_ID = "lookup-error";

/** Message to show for the current state, or null. Exported for tests. */
export function statusMessage(state: LookupState, incomplete: boolean): string | null {
  if (incomplete) return INCOMPLETE_NUMBER;
  if (state.phase !== "failed") return null;
  const { outcome } = state;
  switch (outcome.kind) {
    case "not_found":
      return NOT_FOUND;
    case "invalid":
      return INVALID_NUMBER;
    case "rate_limited":
      return rateLimited(outcome.retryAfterSeconds);
    case "unavailable":
      return UNAVAILABLE;
    case "error":
      return NETWORK_ERROR;
  }
}

/**
 * Loading and error feedback under the keypad.
 * Two live regions: role="status" (polite) for progress, role="alert" (assertive)
 * for errors, so screen readers announce problems immediately.
 */
export function StudentLookupStatus({
  state,
  incomplete,
}: {
  state: LookupState;
  incomplete: boolean;
}) {
  const message = statusMessage(state, incomplete);
  // One wrapper so the (usually empty) live regions take no layout space. The regions
  // stay in the DOM permanently: screen readers only announce changes to regions
  // that already existed.
  return (
    <div>
      <p role="status" className="text-center text-xl font-semibold text-otu-blue empty:hidden">
        {state.phase === "loading" ? LOOKING_UP : ""}
      </p>
      <div role="alert" id={LOOKUP_ERROR_ID}>
        {message ? (
          <p className="flex items-start gap-3 rounded-2xl border-2 border-otu-orange bg-otu-orange-soft px-5 py-4 text-xl font-semibold text-otu-navy">
            <AlertIcon className="mt-0.5 h-7 w-7 shrink-0 text-otu-orange" />
            <span>{message}</span>
          </p>
        ) : null}
      </div>
    </div>
  );
}
