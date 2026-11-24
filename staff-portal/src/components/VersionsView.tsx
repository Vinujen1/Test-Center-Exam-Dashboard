"use client";

import { useState } from "react";

import { api, type Version } from "@/lib/api";
import { formatDateTime, shortId } from "@/lib/labels";
import { can, useSession } from "@/lib/session";
import { useLoad } from "@/lib/useLoad";

import { ConfirmDialog } from "./ConfirmDialog";
import { Badge, Loading, Notice, PageHeader, SECONDARY } from "./ui";

const ROWS: { label: string; value: (v: Version) => string | number }[] = [
  { label: "Published", value: (v) => formatDateTime(v.published_at) },
  { label: "Published by", value: (v) => v.published_by },
  { label: "Reason", value: (v) => v.reason || "—" },
  { label: "Students", value: (v) => v.summary.unique_students },
  { label: "Exam records", value: (v) => v.summary.records },
  { label: "Incomplete records", value: (v) => v.summary.incomplete_rows },
  { label: "Rows without a student number", value: (v) => v.summary.unmatchable_rows },
  { label: "Students asked to see staff", value: (v) => v.summary.students_needing_staff },
  {
    label: "Rooms not shown on map",
    value: (v) => v.locations.filter((l) => l.status !== "mapped").length,
  },
];

/** History of published schedules; compare two; Admins can roll back with a reason. */
export function VersionsView() {
  const { state } = useSession();
  const versions = useLoad(api.versions);
  const [compare, setCompare] = useState<string[]>([]);
  const [target, setTarget] = useState<Version | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const isAdmin = can(state, "rollback");

  const toggle = (id: string) =>
    setCompare((ids) =>
      ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id].slice(-2),
    );

  const rollback = async () => {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      await api.rollback(target.version_id, reason.trim());
      setDone(`${target.original_filename} is the active schedule again.`);
      setTarget(null);
      setReason("");
      await versions.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Rollback failed. Nothing was changed.");
    } finally {
      setBusy(false);
    }
  };

  const compared = (versions.data ?? []).filter((v) => compare.includes(v.version_id));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Version history"
        description="Every schedule that has been published. Earlier versions are kept unchanged and can be restored."
      />
      {done ? <Notice tone="ok" title="Rolled back">{done} The kiosk switches within a few seconds.</Notice> : null}
      {error ? <Notice tone="bad" title="Not rolled back">{error}</Notice> : null}
      {versions.loading ? <Loading /> : null}
      {versions.data?.length === 0 ? <Notice tone="info">Nothing has been published yet.</Notice> : null}

      {versions.data && versions.data.length > 0 ? (
        <table className="w-full rounded-2xl bg-white text-left">
          <caption className="sr-only">Published versions, newest first</caption>
          <thead>
            <tr className="border-b border-otu-line text-sm">
              <th scope="col" className="p-3">Compare</th>
              <th scope="col" className="p-3">File</th>
              <th scope="col" className="p-3">Published</th>
              <th scope="col" className="p-3 text-right">Students</th>
              <th scope="col" className="p-3">Status</th>
              <th scope="col" className="p-3">
                <span className="sr-only">Action</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {versions.data.map((v) => (
              <tr key={v.version_id} className="border-b border-otu-line/60">
                <td className="p-3">
                  <input
                    type="checkbox"
                    className="h-5 w-5"
                    aria-label={`Compare ${v.original_filename} (${shortId(v.version_id)})`}
                    checked={compare.includes(v.version_id)}
                    onChange={() => toggle(v.version_id)}
                  />
                </td>
                <td className="p-3 font-medium">
                  {v.original_filename}{" "}
                  <span className="text-sm text-otu-navy/60" title={v.version_id}>
                    …{shortId(v.version_id)}
                  </span>
                </td>
                <td className="p-3 text-sm">
                  {formatDateTime(v.published_at)} by {v.published_by}
                </td>
                <td className="p-3 text-right tabular-nums">{v.summary.unique_students}</td>
                <td className="p-3">{v.is_active ? <Badge tone="ok">Active</Badge> : null}</td>
                <td className="p-3 text-right">
                  {isAdmin && !v.is_active ? (
                    <button
                      type="button"
                      className={`${SECONDARY} min-h-9 text-sm`}
                      onClick={() => {
                        setDone(null);
                        setTarget(v);
                      }}
                    >
                      Roll back to this<span className="sr-only"> ({v.original_filename})</span>
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {compared.length === 2 ? (
        <table className="w-full rounded-2xl bg-white text-left">
          <caption className="mb-2 text-left text-lg font-semibold">Comparison</caption>
          <thead>
            <tr className="border-b border-otu-line text-sm">
              <th scope="col" className="p-3">
                <span className="sr-only">Measure</span>
              </th>
              {compared.map((v) => (
                <th key={v.version_id} scope="col" className="p-3">
                  {v.original_filename} …{shortId(v.version_id)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => (
              <tr key={row.label} className="border-b border-otu-line/60">
                <th scope="row" className="p-3 text-sm font-medium">{row.label}</th>
                {compared.map((v) => (
                  <td key={v.version_id} className="p-3 tabular-nums">{row.value(v)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-sm text-otu-navy/70">Tick two versions to compare them.</p>
      )}

      <ConfirmDialog
        open={target !== null}
        title="Roll back to this version?"
        confirmLabel="Yes, roll back"
        busy={busy}
        onCancel={() => setTarget(null)}
        onConfirm={() => void rollback()}
      >
        <p>
          <strong>{target?.original_filename}</strong> (published{" "}
          {target ? formatDateTime(target.published_at) : ""}) will become the schedule students see.
          Nothing in the history is deleted.
        </p>
        <label htmlFor="rollback-reason" className="mt-4 block font-medium">
          Reason (optional)
        </label>
        <input
          id="rollback-reason"
          value={reason}
          maxLength={200}
          onChange={(e) => setReason(e.target.value)}
          className="mt-1 w-full rounded-xl border-2 border-otu-line px-3 py-2 focus:border-otu-blue focus:outline-none"
        />
      </ConfirmDialog>
    </div>
  );
}
