import type { Comparison, Draft, LocationUse, Summary } from "@/lib/api";
import {
  CATEGORY_LABELS,
  DRAFT_STATE,
  ISSUE_LABELS,
  LOCATION_STATUS,
  SOURCE_LABELS,
  formatDateTime,
} from "@/lib/labels";

import { Badge, Notice, StatCard } from "./ui";

const MAX_ROWS_PER_GROUP = 25;

/** Counts only: never student numbers, names, accommodations or comments. */
export function SummaryCards({ summary, locations }: { summary: Summary; locations: LocationUse[] }) {
  const counts = summary.issue_counts;
  const unresolved = locations.filter((l) => l.status !== "mapped");
  const missingRooms = locations.find((l) => l.status === "missing")?.exams ?? 0;
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard label="Rows processed" value={summary.data_rows} />
      <StatCard label="Matchable students" value={summary.unique_students} hint={`${summary.records} exam records`} tone="ok" />
      <StatCard label="Rows without a valid student number" value={summary.unmatchable_rows} tone={summary.unmatchable_rows ? "bad" : "ok"} />
      <StatCard label="Incomplete records (kept)" value={summary.incomplete_rows} tone={summary.incomplete_rows ? "warn" : "ok"} />
      <StatCard label="Conflicting assignments" value={(counts.conflicting_records ?? 0) + (counts.overlapping_exams ?? 0)} tone={counts.conflicting_records || counts.overlapping_exams ? "warn" : "ok"} />
      <StatCard label="Duplicate rows" value={counts.duplicate_row ?? 0} tone={counts.duplicate_row ? "warn" : "ok"} />
      <StatCard label="Exams with no room" value={missingRooms} tone={missingRooms ? "bad" : "ok"} />
      <StatCard
        label="Rooms not shown on map"
        value={unresolved.filter((l) => l.status !== "missing").length}
        hint="Unknown or awaiting verification"
        tone={unresolved.length ? "warn" : "ok"}
      />
    </div>
  );
}

/** Blocking problems vs. warnings, in one line each, so staff know what matters. */
export function VerdictBanner({ draft }: { draft: Draft }) {
  if (draft.rejection) return null; // the rejection notice already says it all
  const s = draft.summary;
  if (!s) return null;
  const unmapped = draft.locations
    .filter((l) => l.status === "unknown" || l.status === "unverified")
    .reduce((n, l) => n + l.exams, 0);
  const review =
    (s.issue_counts.duplicate_row ?? 0) +
    (s.issue_counts.conflicting_records ?? 0) +
    (s.issue_counts.overlapping_exams ?? 0) +
    (s.issue_counts.end_not_after_start ?? 0);
  const warnings = s.incomplete_rows + review + unmapped + (s.comparison?.significant_drop ? 1 : 0);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Notice tone={s.unmatchable_rows ? "bad" : "ok"} title="Errors (rows left out)">
        {s.unmatchable_rows
          ? `${s.unmatchable_rows} row(s) have no valid student number and will not be shown.`
          : "None. Every row with a student number was kept."}
      </Notice>
      <Notice tone={warnings ? "warn" : "ok"} title="Warnings (kept, please check)">
        {warnings
          ? `${s.incomplete_rows} incomplete, ${review} duplicate/conflict, ${unmapped} exam(s) in rooms not on the map` +
            (s.comparison?.significant_drop ? ", far fewer exams than the active schedule." : ".")
          : "None."}
      </Notice>
    </div>
  );
}

/** How this file differs from what students see now. Counts only. */
export function ComparisonPanel({ comparison }: { comparison: Comparison | null }) {
  if (!comparison) {
    return <p className="text-sm text-otu-navy/75">Nothing is published yet, so there is nothing to compare with.</p>;
  }
  const delta = comparison.records_delta;
  return (
    <div className="space-y-3">
      {comparison.significant_drop ? (
        <Notice tone="warn" title="Much smaller than the active schedule">
          This file has far fewer exam records than the schedule students see now. If that is
          not expected (for example, a partly copied export), do not publish it.
        </Notice>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Exam records vs. active" value={delta > 0 ? `+${delta}` : `${delta}`} hint={`active has ${comparison.active_records}`} tone={comparison.significant_drop ? "warn" : "info"} />
        <StatCard label="Students also in active" value={comparison.students_kept} hint={`of ${comparison.active_students}`} tone="info" />
        <StatCard label="New students" value={comparison.students_added} tone="info" />
        <StatCard label="Students no longer listed" value={comparison.students_removed} tone="info" />
      </div>
    </div>
  );
}

export function LocationTable({ locations }: { locations: LocationUse[] }) {
  if (locations.length === 0) return null;
  return (
    <table className="w-full text-left">
      <caption className="mb-2 text-left text-lg font-semibold">Rooms and areas in this file</caption>
      <thead>
        <tr className="border-b border-otu-line text-sm">
          <th scope="col" className="py-2">Room / area</th>
          <th scope="col" className="py-2 text-right">Exams</th>
          <th scope="col" className="py-2 pl-4">Kiosk map</th>
        </tr>
      </thead>
      <tbody>
        {locations.map((l) => {
          const status = LOCATION_STATUS[l.status] ?? { label: l.status, tone: "warn" as const };
          return (
            <tr key={`${l.label}-${l.status}`} className="border-b border-otu-line/60">
              <td className="py-2">{l.label}</td>
              <td className="py-2 text-right tabular-nums">{l.exams}</td>
              <td className="py-2 pl-4">
                <Badge tone={status.tone}>{status.label}</Badge>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function DraftReport({ draft }: { draft: Draft }) {
  const state = DRAFT_STATE[draft.state];
  const groups = ["unmatchable", "incomplete", "review"] as const;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-2xl font-semibold">{draft.original_filename}</h2>
        <Badge tone={state.tone}>{state.label}</Badge>
      </div>
      <p className="text-sm text-otu-navy/75">
        {draft.source ? `${SOURCE_LABELS[draft.source] ?? draft.source} · ` : ""}
        {formatDateTime(draft.created_at)} · by {draft.created_by}
      </p>
      <VerdictBanner draft={draft} />
      {draft.rejection ? (
        <Notice tone="bad" title="This file cannot be used">
          {draft.rejection.message}
        </Notice>
      ) : null}
      {draft.summary ? <SummaryCards summary={draft.summary} locations={draft.locations} /> : null}
      {draft.summary ? (
        <section aria-label="Compared with the active schedule" className="space-y-2">
          <h3 className="text-lg font-semibold">Compared with the active schedule</h3>
          <ComparisonPanel comparison={draft.summary.comparison} />
        </section>
      ) : null}
      {groups.map((category) => {
        const issues = draft.issues.filter((i) => i.category === category);
        if (issues.length === 0) return null;
        const info = CATEGORY_LABELS[category];
        return (
          <details key={category} className="rounded-2xl border border-otu-line bg-white p-4" open={category !== "incomplete"}>
            <summary className="cursor-pointer text-lg font-semibold">
              {info.title} ({issues.length})
            </summary>
            <p className="mt-1 text-sm text-otu-navy/75">{info.help}</p>
            <ul className="mt-3 space-y-1">
              {issues.slice(0, MAX_ROWS_PER_GROUP).map((i) => (
                <li key={`${i.row}-${i.code}`} className="text-sm">
                  <span className="font-semibold tabular-nums">Row {i.row}:</span> {ISSUE_LABELS[i.code] ?? i.code}
                </li>
              ))}
            </ul>
            {issues.length > MAX_ROWS_PER_GROUP ? (
              <p className="mt-2 text-sm text-otu-navy/75">…and {issues.length - MAX_ROWS_PER_GROUP} more rows.</p>
            ) : null}
          </details>
        );
      })}
      <LocationTable locations={draft.locations} />
    </div>
  );
}
