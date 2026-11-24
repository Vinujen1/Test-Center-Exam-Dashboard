import type { ReactNode } from "react";

type Tone = "ok" | "warn" | "bad" | "info";

const TONES: Record<Tone, string> = {
  ok: "bg-ok-soft text-ok border-ok/30",
  warn: "bg-otu-orange-soft text-otu-navy border-otu-orange/50",
  bad: "bg-bad-soft text-bad border-bad/30",
  info: "bg-otu-sky text-otu-blue border-otu-blue/30",
};

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-3 py-0.5 text-sm font-semibold ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

export function Notice({
  tone,
  title,
  children,
}: {
  tone: Tone;
  title?: string;
  children?: ReactNode;
}) {
  // Errors interrupt (alert); everything else is announced politely (status).
  return (
    <div
      role={tone === "bad" ? "alert" : "status"}
      className={`rounded-xl border px-4 py-3 ${TONES[tone]}`}
    >
      {title ? <p className="font-semibold">{title}</p> : null}
      {children ? <div className="mt-0.5 text-sm">{children}</div> : null}
    </div>
  );
}

const ACCENTS: Record<Tone, string> = {
  ok: "border-l-ok",
  warn: "border-l-otu-orange",
  bad: "border-l-bad",
  info: "border-l-otu-blue",
};

export function StatCard({
  label,
  value,
  hint,
  tone = "info",
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: Tone;
}) {
  return (
    <div className={`rounded-2xl border border-l-4 border-otu-line ${ACCENTS[tone]} bg-white p-4`}>
      <p className="text-sm font-medium text-otu-navy/70">{label}</p>
      <p className="mt-1 text-3xl font-bold tabular-nums">{value}</p>
      {hint ? <p className="mt-1 text-sm text-otu-navy/70">{hint}</p> : null}
    </div>
  );
}

export function PageHeader({ title, description }: { title: string; description?: string }) {
  return (
    <header className="mb-6">
      <h1 className="text-3xl font-bold">{title}</h1>
      {description ? <p className="mt-1 max-w-3xl text-otu-navy/75">{description}</p> : null}
    </header>
  );
}

export function Panel({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-otu-line bg-white p-5">
      {title ? <h2 className="mb-3 text-xl font-semibold">{title}</h2> : null}
      {children}
    </section>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="flex items-center gap-3 text-otu-navy/80">
      <span
        aria-hidden="true"
        className="h-4 w-4 animate-spin rounded-full border-2 border-otu-blue border-t-transparent"
      />
      {label}
    </p>
  );
}

export const BUTTON =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-5 font-semibold " +
  "focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 " +
  "disabled:cursor-not-allowed disabled:opacity-50";
export const PRIMARY = `${BUTTON} bg-otu-navy text-white hover:bg-otu-navy/90`;
export const ACCENT = `${BUTTON} bg-otu-orange text-otu-navy hover:bg-otu-orange/90`;
export const SECONDARY = `${BUTTON} border-2 border-otu-line bg-white text-otu-navy hover:border-otu-navy`;
