"use client";

import { useState } from "react";

import { api, type Draft, type Version } from "@/lib/api";
import { formatDateTime, shortId } from "@/lib/labels";
import { can, useSession } from "@/lib/session";
import { useLoad } from "@/lib/useLoad";

import { ConfirmDialog } from "./ConfirmDialog";
import { ComparisonPanel, SummaryCards, VerdictBanner } from "./DraftReport";
import { ACCENT, Loading, Notice, PageHeader, Panel } from "./ui";

/** Publishing is a deliberate act: choose, review, (reason), confirm. Never automatic. */
export function Publisher() {
  const { state } = useSession();
  const drafts = useLoad(api.drafts);
  const [chosen, setChosen] = useState<Draft | null>(null);
  const [reason, setReason] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [published, setPublished] = useState<Version | null>(null);

  if (!can(state, "publish")) {
    return (
      <Notice tone="info" title="Administrators only">
        Your role can upload and check schedules. An administrator publishes them.
      </Notice>
    );
  }

  const ready = (drafts.data ?? []).filter((d) => d.ready_to_publish);

  const choose = async (id: string) => {
    setError(null);
    setPublished(null);
    setAcknowledged(false);
    try {
      setChosen(await api.draft(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not open the draft.");
    }
  };

  const publish = async () => {
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const version = await api.publish(chosen.draft_id, reason.trim(), acknowledged);
      setPublished(version);
      setChosen(null);
      setReason("");
      await drafts.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Publishing failed. Nothing was changed.");
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Publish schedule" description="Make a checked file the schedule students see on the kiosk." />
      {published ? (
        <Notice tone="ok" title="Published">
          {published.original_filename} is now the active schedule (version …{shortId(published.version_id)}).
          The kiosk switches within a few seconds.
        </Notice>
      ) : null}
      {error ? <Notice tone="bad" title="Not published">{error}</Notice> : null}

      <Panel title="1. Choose a checked file">
        {drafts.loading ? <Loading /> : null}
        {!drafts.loading && ready.length === 0 ? (
          <p className="text-otu-navy/70">No files are ready. Upload a file first.</p>
        ) : null}
        <fieldset className="space-y-2">
          <legend className="sr-only">Files ready to publish</legend>
          {ready.map((d) => (
            <label key={d.draft_id} className="flex cursor-pointer items-center gap-3 rounded-xl border border-otu-line p-3 hover:bg-otu-sky">
              <input type="radio" name="draft" className="h-5 w-5" checked={chosen?.draft_id === d.draft_id} onChange={() => void choose(d.draft_id)} />
              <span className="font-medium">{d.original_filename}</span>
              <span className="text-sm text-otu-navy/70">uploaded {formatDateTime(d.created_at)} · {d.records} exam records</span>
            </label>
          ))}
        </fieldset>
      </Panel>

      {chosen?.summary ? (
        <>
          <Panel title="2. Review">
            <div className="space-y-4">
              <VerdictBanner draft={chosen} />
              <SummaryCards summary={chosen.summary} locations={chosen.locations} />
              <h3 className="text-lg font-semibold">Compared with the active schedule</h3>
              <ComparisonPanel comparison={chosen.summary.comparison} />
            </div>
          </Panel>
          <Panel title="3. Publish">
            <label htmlFor="publish-reason" className="block font-medium">
              Reason (optional)
            </label>
            <input
              id="publish-reason"
              value={reason}
              maxLength={200}
              onChange={(e) => setReason(e.target.value)}
              placeholder="e.g. December 10 exam day"
              className="mt-1 w-full max-w-xl rounded-xl border-2 border-otu-line px-3 py-2 focus:border-otu-blue focus:outline-none"
            />
            <p className="mt-1 text-sm text-otu-navy/70">Do not include student numbers or names.</p>
            {chosen.summary.comparison?.significant_drop ? (
              <label className="mt-4 flex max-w-xl items-start gap-3 rounded-xl border-2 border-amber-500 bg-amber-50 p-3">
                <input
                  type="checkbox"
                  className="mt-1 h-5 w-5"
                  checked={acknowledged}
                  onChange={(e) => setAcknowledged(e.target.checked)}
                />
                <span>
                  I have checked this file. It is <strong>much smaller</strong> than the active
                  schedule, and that is expected.
                </span>
              </label>
            ) : null}
            <button
              type="button"
              className={`${ACCENT} mt-4`}
              disabled={busy || (Boolean(chosen.summary.comparison?.significant_drop) && !acknowledged)}
              onClick={() => setConfirming(true)}
            >
              Publish to kiosk…
            </button>
          </Panel>
        </>
      ) : null}

      <ConfirmDialog
        open={confirming}
        title="Publish this schedule?"
        confirmLabel="Yes, publish"
        busy={busy}
        onCancel={() => setConfirming(false)}
        onConfirm={() => void publish()}
      >
        <p>
          <strong>{chosen?.original_filename}</strong> will replace the schedule students see on the
          kiosk within a few seconds. You can roll back from Version history.
        </p>
      </ConfirmDialog>
    </div>
  );
}
