"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ACCENT, Notice, PRIMARY } from "@/components/ui";
import { ApiError, type AuthOptions, MICROSOFT_SIGN_IN_URL, api } from "@/lib/api";
import { useSession } from "@/lib/session";

/** Fixed messages for the server's ?error= codes. Details stay in the server's audit log. */
const SIGN_IN_ERRORS: Record<string, { title: string; text: string }> = {
  signin_failed: {
    title: "Sign-in did not complete",
    text:
      "Please try again. If it keeps happening, your account may not have access to the " +
      "Staff Portal: contact the Test Centre manager or IT.",
  },
  unavailable: {
    title: "Microsoft sign-in could not be reached",
    text: "Check this computer's network connection, then try again.",
  },
};

type Mode = AuthOptions["mode"] | "loading" | "unreachable";

/**
 * Sign-in. What is offered comes from the server (/auth/options):
 *  - "entra": "Sign in with Microsoft" (a full-page navigation; the server talks to
 *    Microsoft and only ever gives this page a session cookie it cannot read);
 *  - "development": fixed test identities (KIOSK_ENV=development only, synthetic data);
 *  - "none": sign-in is not configured.
 * Roles are always assigned by the server.
 */
export default function SignInPage() {
  const { state, refresh } = useSession();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("loading");
  const [returned, setReturned] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "signed-in") router.replace("/");
  }, [state.status, router]);

  useEffect(() => {
    // The server sends the browser back here with a fixed code when sign-in fails.
    // Only known codes are shown (own keys only: never "constructor" and the like).
    const code = new URLSearchParams(window.location.search).get("error");
    const known = code !== null && Object.hasOwn(SIGN_IN_ERRORS, code) ? code : null;
    let active = true;
    const settle = (next: Mode) => {
      if (!active) return;
      setReturned(known);
      setMode(next);
    };
    api
      .authOptions()
      .then((options) => settle(options.mode))
      .catch(() => settle("unreachable"));
    return () => {
      active = false;
    };
  }, []);

  const signIn = async (identity: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.devLogin(identity);
      await refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setError("Development sign-in is turned off on this server.");
      } else {
        setError(e instanceof Error ? e.message : "Sign-in failed.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <div className="w-full max-w-lg rounded-3xl border border-otu-line bg-white p-8 shadow-sm">
        <div className="mb-6 flex items-center gap-4 rounded-2xl bg-otu-navy p-4 text-white">
          <Image
            src="/brand/ontario-tech-mark.png"
            alt="Ontario Tech University logo"
            width={96}
            height={106}
            className="h-12 w-auto"
          />
          <div>
            <p className="text-xl font-bold">Ontario Tech University</p>
            <p>
              Test Centre <span className="text-white/60">|</span>{" "}
              <span className="font-semibold text-otu-orange">Staff Portal</span>
            </p>
          </div>
        </div>
        <h1 className="text-2xl font-bold">Sign in</h1>
        {state.status === "expired" ? (
          <div className="mt-4">
            <Notice tone="warn" title="Your session has ended">
              For your security you were signed out after a period of inactivity or at the end
              of the maximum session length. Please sign in again to continue.
            </Notice>
          </div>
        ) : null}
        {returned ? (
          <div className="mt-4">
            <Notice tone="bad" title={SIGN_IN_ERRORS[returned].title}>
              {SIGN_IN_ERRORS[returned].text}
            </Notice>
          </div>
        ) : null}
        {mode === "loading" ? (
          <p className="mt-6 text-otu-navy/75" aria-live="polite">
            Checking how to sign in...
          </p>
        ) : mode === "unreachable" ? (
          <div className="mt-4">
            <Notice tone="bad" title="The staff server could not be reached">
              Please check that the Test Centre services are running, then reload this page.
            </Notice>
          </div>
        ) : state.status === "not-configured" || mode === "none" ? (
          <div className="mt-4">
            <Notice tone="bad" title="Sign-in is not available">
              {state.status === "not-configured"
                ? state.message
                : "Staff sign-in is not configured on this server. Please contact IT."}
            </Notice>
          </div>
        ) : mode === "entra" ? (
          <div className="mt-6 grid gap-3">
            <a className={`${PRIMARY} text-center`} href={MICROSOFT_SIGN_IN_URL}>
              Sign in with Microsoft
            </a>
            <p className="text-sm text-otu-navy/75">
              Use your Ontario Tech account. Only staff who have been given access to the Staff
              Portal can sign in.
            </p>
          </div>
        ) : (
          <>
            <div className="mt-4">
              <Notice tone="warn" title="Development sign-in">
                Test identities for local development with synthetic data only. Never use
                real student records with development sign-in.
              </Notice>
            </div>
            <div className="mt-6 grid gap-3">
              <button
                type="button"
                className={PRIMARY}
                disabled={busy}
                onClick={() => void signIn("dev-staff")}
              >
                Sign in as Test Staff
              </button>
              <button
                type="button"
                className={ACCENT}
                disabled={busy}
                onClick={() => void signIn("dev-admin")}
              >
                Sign in as Test Admin
              </button>
            </div>
            {error ? (
              <div className="mt-4">
                <Notice tone="bad">{error}</Notice>
              </div>
            ) : null}
          </>
        )}
      </div>
    </main>
  );
}
