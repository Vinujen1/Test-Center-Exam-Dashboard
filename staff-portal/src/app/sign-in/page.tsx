"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ACCENT, Notice, PRIMARY } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useSession } from "@/lib/session";

/**
 * DEVELOPMENT sign-in. Choosing a test identity is only possible when the server runs
 * with KIOSK_ENV=development and KIOSK_ADMIN_AUTH=development; otherwise the server
 * refuses it. Roles are assigned by the server. Phase 7B replaces this page with
 * "Sign in with Microsoft".
 */
export default function SignInPage() {
  const { state, refresh } = useSession();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "signed-in") router.replace("/");
  }, [state.status, router]);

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
        {state.status === "not-configured" ? (
          <div className="mt-4">
            <Notice tone="bad" title="Sign-in is not available">
              {state.message}
            </Notice>
          </div>
        ) : (
          <>
            <div className="mt-4">
              <Notice tone="warn" title="Development sign-in">
                Test identities for local development with synthetic data only. Staff will
                sign in with their Microsoft university account once Phase 7B is approved.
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
