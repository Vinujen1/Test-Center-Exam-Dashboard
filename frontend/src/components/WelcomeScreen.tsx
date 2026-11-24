"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import type { LookupState } from "@/hooks/useStudentLookup";
import { useInactivityTimer } from "@/hooks/useInactivityTimer";
import { PRIVACY_NOTE } from "@/lib/copy";
import { STUDENT_NUMBER_LENGTH, isCompleteStudentNumber } from "@/lib/studentNumber";

import { ArrowRightIcon, ShieldIcon } from "./icons";
import { KioskFooter, KioskHeader } from "./KioskHeader";
import { StudentKeypad } from "./StudentKeypad";
import { LOOKUP_ERROR_ID, StudentLookupStatus, statusMessage } from "./StudentLookupStatus";
import { StudentNumberInput } from "./StudentNumberInput";

export const SESSION_TIMEOUT_SECONDS = 60;

type Props = {
  state: LookupState; // idle | loading | failed (found renders the results screen instead)
  onSubmit: (studentNumber: string) => void;
  onEndSession: () => void;
  onClearOutcome: () => void; // forget the previous lookup's error once the student edits
};

/**
 * Screen 1 (reference: "Front UI.png"): enter a student number.
 * The digits live in THIS component's state, and KioskApp remounts it with a new
 * `key` for every session, so nothing typed survives into the next session.
 */
export function WelcomeScreen({ state, onSubmit, onEndSession, onClearOutcome }: Props) {
  const [digits, setDigits] = useState("");
  const [incomplete, setIncomplete] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const loading = state.phase === "loading";

  useEffect(() => {
    inputRef.current?.focus({ preventScroll: true });
  }, []);

  // A half-typed number or an error message is student data too: clear it after
  // 60 s of inactivity even on this screen (no visible countdown needed here).
  useInactivityTimer({
    enabled: digits !== "" || state.phase !== "idle",
    timeoutSeconds: SESSION_TIMEOUT_SECONDS,
    onTimeout: onEndSession,
  });

  // Accepts a value or an updater. Keypad taps use the updater form
  // (prev => prev + digit) so rapid taps never read a stale `digits` value.
  const change = (next: string | ((previous: string) => string)) => {
    setDigits(next);
    setIncomplete(false);
    if (state.phase === "failed") onClearOutcome(); // an old error no longer applies
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (loading) return; // a second click/Enter while waiting does nothing
    if (!isCompleteStudentNumber(digits)) {
      setIncomplete(true); // friendly local message; no request is sent
      inputRef.current?.focus();
      return;
    }
    onSubmit(digits);
  };

  const hasError = statusMessage(state, incomplete) !== null;

  return (
    <div className="flex min-h-dvh flex-col">
      <KioskHeader />
      <main className="flex flex-1 flex-col items-center px-4 py-6 sm:px-8">
        <h1 className="text-center text-4xl font-bold sm:text-5xl">Welcome to the Test Centre</h1>
        <p className="mt-3 text-center text-xl sm:text-2xl">
          Please enter your student number to find your exam.
        </p>

        <form
          noValidate
          onSubmit={submit}
          aria-busy={loading}
          className="mt-6 flex w-full max-w-3xl flex-col gap-4 rounded-3xl border border-otu-line bg-white p-5 shadow-sm sm:p-7"
        >
          <StudentNumberInput
            ref={inputRef}
            value={digits}
            onChange={change}
            disabled={loading}
            invalid={hasError}
            errorId={LOOKUP_ERROR_ID}
          />
          <StudentKeypad
            disabled={loading}
            full={digits.length >= STUDENT_NUMBER_LENGTH}
            onDigit={(d) => change((prev) => (prev + d).slice(0, STUDENT_NUMBER_LENGTH))}
            onBackspace={() => change((prev) => prev.slice(0, -1))}
            onClear={() => change("")}
          />
          <button
            type="submit"
            disabled={loading}
            className="flex min-h-20 items-center justify-center gap-3 rounded-2xl bg-otu-orange text-3xl font-bold text-otu-navy shadow-sm focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-navy/50 disabled:cursor-wait disabled:opacity-60"
          >
            {loading ? "Searching…" : "Find My Exam"}
            {!loading && <ArrowRightIcon className="h-8 w-8" />}
          </button>
          <StudentLookupStatus state={state} incomplete={incomplete} />
        </form>

        <p className="mt-5 flex items-center gap-2 text-lg">
          <ShieldIcon className="h-6 w-6 text-otu-blue" />
          {PRIVACY_NOTE}
        </p>
      </main>
      <KioskFooter />
    </div>
  );
}
