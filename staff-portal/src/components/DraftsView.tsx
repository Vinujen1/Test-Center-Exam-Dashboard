"use client";

import { useState } from "react";

import { api, type Draft } from "@/lib/api";
import { DRAFT_STATE, formatDateTime } from "@/lib/labels";
import { can, useSession } from "@/lib/session";
import { useLoad } from "@/lib/useLoad";

import { DraftReport } from "./DraftReport";
import { Badge, Loading, Notice, PageHeader, SECONDARY } from "./ui";

export function DraftsView() {
  const { state } = useSession();
  const list = useLoad(api.drafts);
  const [selected, setSelected] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
        description="Every uploaded file and what the automatic check found."
      />
      {list.loading ? <Loading /> : null}
      {list.error ? <Notice tone="bad">{list.error}</Notice> : null}
      {list.data?.length === 0 ? <Notice tone="info">No files have been uploaded yet.</Notice> : null}
      {list.data && list.data.length > 0 ? (
        <table className="w-full rounded-2xl bg-white text-left">
          <caption className="sr-only">Uploaded files</caption>
          <thead>
            <tr className="border-b border-otu-line text-sm">
              <th scope="col" className="p-3">File</th>
              <th scope="col" className="p-3">Uploaded</th>
              <th scope="col" className="p-3 text-right">Exam records</th>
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
                <td className="p-3 text-sm">{formatDateTime(d.created_at)}</td>
                <td className="p-3 text-right tabular-nums">{d.records ?? "—"}</td>
                <td className="p-3">
                  <Badge tone={DRAFT_STATE[d.state].tone}>{DRAFT_STATE[d.state].label}</Badge>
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
