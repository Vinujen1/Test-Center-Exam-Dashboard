"use client";

import { useState } from "react";

import { api, type Draft } from "@/lib/api";
import {
  DRAFT_STATE,
  IMPORT_STATUS,
  SOURCE_LABELS,
  describeImportDetail,
  formatDateTime,
  formatExamDate,
} from "@/lib/labels";
import { can, useSession } from "@/lib/session";
import { useLoad } from "@/lib/useLoad";

import { DraftReport } from "./DraftReport";
import { Badge, Loading, Notice, PageHeader, SECONDARY } from "./ui";

export function DraftsView() {
  const { state } = useSession();
  const list = useLoad(api.drafts);
  const imports = useLoad(api.imports);
  const [selected, setSelected] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  // Manual, not automatic: polling would count as activity and keep the staff session
  // alive forever (30-minute idle timeout). The folder is checked every few seconds on
  // the server; Refresh just shows the latest results.
  const refresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([list.reload(), imports.reload()]);
    } finally {
      setRefreshing(false);
    }
  };

  const run = async (action: () => Promise<Draft>, reloadList: boolean) => {
    setBusy(true);
    setError(null);
    try {
      setSelected(await action());
      if (reloadList) await list.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Validation results"
        description="Every file from a portal upload or the incoming folder, and what the automatic check found. Drafts are not live until an administrator publishes them; files from a dated incoming folder are published automatically when that option is on."
      />
      <div className="flex justify-end">
        <button
          type="button"
          className={`${SECONDARY} min-h-9 text-sm`}
          disabled={refreshing}
          onClick={() => void refresh()}
        >
          {refreshing ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      {list.loading ? <Loading /> : null}
      {list.error ? <Notice tone="bad">{list.error}</Notice> : null}
      {list.data?.length === 0 ? <Notice tone="info">No files have been uploaded yet.</Notice> : null}
      {list.data && list.data.length > 0 ? (
        <table className="w-full rounded-2xl bg-white text-left">
          <caption className="sr-only">Uploaded files</caption>
          <thead>
            <tr className="border-b border-otu-line text-sm">
              <th scope="col" className="p-3">File</th>
              <th scope="col" className="p-3">Arrived by</th>
              <th scope="col" className="p-3">Uploaded</th>
              <th scope="col" className="p-3 text-right">Exam records</th>
              <th scope="col" className="p-3 text-right">Errors</th>
              <th scope="col" className="p-3 text-right">Warnings</th>
              <th scope="col" className="p-3">Status</th>
              <th scope="col" className="p-3">
                <span className="sr-only">Action</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {list.data.map((d) => (
              <tr key={d.draft_id} className="border-b border-otu-line/60">
                <td className="p-3 font-medium">{d.original_filename}</td>
                <td className="p-3 text-sm">{d.source ? (SOURCE_LABELS[d.source] ?? d.source) : "—"}</td>
                <td className="p-3 text-sm">{formatDateTime(d.created_at)}</td>
                <td className="p-3 text-right tabular-nums">{d.records ?? "—"}</td>
                <td className={`p-3 text-right tabular-nums ${d.errors ? "font-semibold text-red-800" : ""}`}>{d.state === "rejected" ? "—" : d.errors}</td>
                <td className={`p-3 text-right tabular-nums ${d.warnings ? "font-semibold text-amber-900" : ""}`}>{d.state === "rejected" ? "—" : d.warnings}</td>
                <td className="p-3">
                  <Badge tone={DRAFT_STATE[d.state].tone}>{DRAFT_STATE[d.state].label}</Badge>
                  {d.significant_drop && d.state === "validated" ? (
                    <span className="ml-2"><Badge tone="warn">Much smaller than active</Badge></span>
                  ) : null}
                </td>
                <td className="p-3 text-right">
                  <button
                    type="button"
                    className={`${SECONDARY} min-h-9 text-sm`}
                    disabled={busy}
                    onClick={() => void run(() => api.draft(d.draft_id), false)}
                  >
                    View report<span className="sr-only"> for {d.original_filename}</span>
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {error ? <Notice tone="bad">{error}</Notice> : null}
      {busy ? <Loading label="Working…" /> : null}
      <details open className="rounded-2xl border border-otu-line bg-white p-4">
        <summary className="cursor-pointer text-lg font-semibold">
          Incoming folder activity{imports.data ? ` (${imports.data.length})` : ""}
        </summary>
        <p className="mt-1 text-sm text-otu-navy/75">
          Workbooks copied into the uploads folder (data\uploads, shown as &quot;uploads\…&quot;) are
          added to today&apos;s schedule automatically by the Student Dashboard; its
          IMPORT-STATUS.txt file explains each result. Workbooks copied directly into the protected
          incoming folder are checked automatically
          within a few seconds of the copy finishing and appear above as drafts: an administrator
          must publish them. Workbooks copied into a dated folder (incoming\YYYY-MM-DD) are
          published automatically when that option is turned on. Use Refresh to see new arrivals.
        </p>
        {imports.error ? <Notice tone="bad">{imports.error}</Notice> : null}
        {imports.data && imports.data.length === 0 ? (
          <p className="mt-2 text-otu-navy/70">No files have arrived through the folder yet.</p>
        ) : null}
        {imports.data && imports.data.length > 0 ? (
          <ul className="mt-3 divide-y divide-otu-line">
            {imports.data.map((i) => {
              // A draft was created, but validation rejected it: say so, as the table does.
              const status =
                i.status === "draft_created" && i.detail === "rejected"
                  ? { label: "Cannot be used", tone: "bad" as const }
                  : (IMPORT_STATUS[i.status] ?? { label: i.status, tone: "warn" as const });
              return (
                <li key={`${i.file}-${i.at}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
                  <span className="w-44 text-sm text-otu-navy/70">{formatDateTime(i.at)}</span>
                  <span className="font-medium">{i.file}</span>
                  {i.exam_date ? (
                    <span className="text-sm">for exam day {formatExamDate(i.exam_date)}</span>
                  ) : null}
                  <Badge tone={status.tone}>{status.label}</Badge>
                  <span className="text-sm text-otu-navy/75">{describeImportDetail(i.status, i.detail)}</span>
                  {i.draft_id ? (
                    <button
                      type="button"
                      className={`${SECONDARY} ml-auto min-h-9 text-sm`}
                      disabled={busy}
                      onClick={() => void run(() => api.draft(i.draft_id as string), false)}
                    >
                      View report<span className="sr-only"> for {i.file}</span>
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
      </details>
      {selected ? (
        <section
          aria-label="Validation report"
          className="space-y-4 rounded-3xl border border-otu-line bg-otu-sky p-5"
        >
          <DraftReport draft={selected} />
          {can(state, "validate") && selected.state !== "published" ? (
            <button
              type="button"
              className={SECONDARY}
              disabled={busy}
              onClick={() => void run(() => api.validate(selected.draft_id), true)}
            >
              Check this file again
            </button>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
