"use client";

import { useEffect, useRef, useState } from "react";

import { useSession } from "@/lib/session";

import { Notice, PRIMARY, SECONDARY } from "./ui";

/** Show the warning this long before the idle deadline. */
export const WARNING_MS = 2 * 60 * 1000;
const TICK_MS = 1000;

function mmss(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/**
 * Warns ~2 minutes before the session ends and ends it locally at the deadline.
 *
 * - "Stay signed in" makes one authenticated request; the SERVER moves the idle
 *   deadline, never past the 8-hour limit. When the idle deadline already equals the
 *   8-hour limit, staying cannot help, so only "Sign out now" and "OK" are offered.
 * - Escape counts as "Stay signed in" (the user is evidently present).
 * - Uses the wall clock (Date.now) so time asleep counts; the server is authoritative.
 */
export function SessionExpiryWarning() {
  const { state, timing, staySignedIn, signOut, expire } = useSession();
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dismissedFinal, setDismissedFinal] = useState(false);
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(id);
  }, []);

  const signedIn = state.status === "signed-in" && timing !== null;
  const idleLeft = timing ? timing.idleDeadline - now : Infinity;
  const final = timing ? timing.absoluteDeadline - timing.idleDeadline < TICK_MS : false;
  const open = signedIn && idleLeft <= WARNING_MS && idleLeft > 0 && !(final && dismissedFinal);

  useEffect(() => {
    if (signedIn && idleLeft <= 0) void expire();
  }, [signedIn, idleLeft, expire]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", ""); // test environments without <dialog> support
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [open]);

  const stay = async () => {
    setBusy(true);
    setError(null);
    try {
      await staySignedIn();
      setNow(Date.now());
    } catch (e) {
      // A 401 already ended the session (the dialog unmounts); anything else is shown.
      setError(e instanceof Error ? e.message : "The staff server could not be reached.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={ref}
      aria-labelledby="session-warning-title"
      aria-describedby="session-warning-text"
      onCancel={(event) => {
        event.preventDefault();
        if (busy) return;
        if (final) setDismissedFinal(true);
        else void stay();
      }}
      // m-auto: Tailwind's reset sets margin:0, which would pin a modal <dialog> to the
      // top-left corner instead of the browser's default centring.
      className="m-auto w-[min(32rem,92vw)] rounded-2xl border border-otu-line p-0 backdrop:bg-otu-navy/50"
    >
      {open ? (
        <div className="p-6">
          <h2 id="session-warning-title" className="text-xl font-bold text-otu-navy">
            {final ? "Your session is ending" : "Are you still there?"}
          </h2>
          <p id="session-warning-text" className="mt-3 text-otu-navy">
            {final ? (
              <>
                You have reached the maximum session length. For security, you will be signed
                out in <strong>{mmss(idleLeft)}</strong> and will need to sign in again.
              </>
            ) : (
              <>
                For security, you will be signed out in <strong>{mmss(idleLeft)}</strong>{" "}
                because there has been no activity.
              </>
            )}
          </p>
          {error ? (
            <div className="mt-3">
              <Notice tone="bad">{error}</Notice>
            </div>
          ) : null}
          <div className="mt-6 flex flex-wrap justify-end gap-3">
            <button
              type="button"
              className={SECONDARY}
              disabled={busy}
              onClick={() => void signOut()}
            >
              {final ? "Sign out now" : "Sign out"}
            </button>
            {final ? (
              <button
                type="button"
                className={PRIMARY}
                autoFocus
                onClick={() => setDismissedFinal(true)}
              >
                OK
              </button>
            ) : (
              <button
                type="button"
                className={PRIMARY}
                autoFocus
                disabled={busy}
                onClick={() => void stay()}
              >
                {busy ? "Working…" : "Stay signed in"}
              </button>
            )}
          </div>
        </div>
      ) : null}
    </dialog>
  );
}
