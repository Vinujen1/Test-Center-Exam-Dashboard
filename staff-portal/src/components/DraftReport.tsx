import type { Draft, LocationUse, Summary } from "@/lib/api";
import { CATEGORY_LABELS, DRAFT_STATE, ISSUE_LABELS, LOCATION_STATUS } from "@/lib/labels";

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
      {draft.rejection ? (
        <Notice tone="bad" title="This file cannot be used">
          {draft.rejection.message}
        </Notice>
      ) : null}
      {draft.summary ? <SummaryCards summary={draft.summary} locations={draft.locations} /> : null}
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
