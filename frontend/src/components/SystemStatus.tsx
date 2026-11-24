"use client";

import { useEffect, useState } from "react";

import { fetchHealth } from "@/lib/api";

type Status =
  | { kind: "loading" }
  | { kind: "ok"; version: string }
  | { kind: "error"; message: string };

/**
 * Phase 1 wiring check: proves the browser -> FastAPI path works end to end.
 * Replaced by the real check-in flow in Phase 4.
 */
export function SystemStatus() {
  const [status, setStatus] = useState<Status>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((health) => setStatus({ kind: "ok", version: health.version }))
      .catch((error: unknown) => {
        if (controller.signal.aborted) return; // component unmounted: ignore
        setStatus({
          kind: "error",
          message: error instanceof Error ? error.message : "Unknown error",
        });
      });
    return () => controller.abort();
  }, []);

  const dot =
    status.kind === "ok"
      ? "bg-emerald-500"
      : status.kind === "error"
        ? "bg-otu-orange"
        : "bg-slate-400 animate-pulse";

  return (
    <p
      role="status"
      aria-live="polite"
      className="inline-flex items-center gap-3 rounded-full border border-otu-navy/15 bg-white px-5 py-2 text-base text-otu-navy"
    >
      <span aria-hidden="true" className={`h-3 w-3 rounded-full ${dot}`} />
      {status.kind === "loading" && "Checking kiosk service…"}
      {status.kind === "ok" && `Kiosk service online (v${status.version})`}
      {status.kind === "error" && `${status.message}. Please contact Test Centre staff.`}
    </p>
  );
}
