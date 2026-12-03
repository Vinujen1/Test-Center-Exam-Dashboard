"use client";

import Link from "next/link";

import { PortalShell } from "@/components/PortalShell";
import { Badge, Loading, Notice, PageHeader, Panel, SECONDARY, StatCard } from "@/components/ui";
import { api } from "@/lib/api";
import { formatDateTime, shortId } from "@/lib/labels";
import { useState } from "react";

import { can, useSession } from "@/lib/session";
import { useLoad } from "@/lib/useLoad";

function DownloadActive() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const download = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.downloadActiveWorkbook();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The download failed.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-2">
      <button type="button" className={SECONDARY} disabled={busy} onClick={() => void download()}>
        {busy ? "Downloading…" : "Download current Excel"}
      </button>
      <p className="text-sm text-otu-navy/70">
        To change the schedule: edit the downloaded file in Excel, save it, then upload it again
        (or copy it into the incoming folder). The live schedule is never edited directly.
      </p>
      {error ? <Notice tone="bad">{error}</Notice> : null}
    </div>
  );
}

function Dashboard() {
  const { state } = useSession();
  const { data, error, loading } = useLoad(api.dashboard);
  if (loading) return <Loading label="Loading the dashboard…" />;
  if (error || !data) return <Notice tone="bad" title="The dashboard could not be loaded">{error}</Notice>;

  const { active, counts } = data;
  return (
    <div className="space-y-6">
      <PageHeader title="Dashboard" description="What the kiosk is showing students right now. Counts only; no student details." />

      {data.active_problem ? <Notice tone="bad" title="Attention needed">{data.active_problem}</Notice> : null}

      <Panel title="Active schedule">
        {active ? (
          <div className="flex flex-wrap items-center gap-x-8 gap-y-2">
            <Badge tone="ok">Live on kiosk</Badge>
            <p><span className="text-otu-navy/70">File:</span> <strong>{active.version.original_filename}</strong></p>
            <p><span className="text-otu-navy/70">Version:</span> <strong title={active.version.version_id}>…{shortId(active.version.version_id)}</strong></p>
            <p><span className="text-otu-navy/70">{active.action === "rollback" ? "Restored" : "Published"}:</span> <strong>{formatDateTime(active.activated_at)}</strong> by {active.activated_by}</p>
            {active.reason ? <p><span className="text-otu-navy/70">Reason:</span> {active.reason}</p> : null}
            <p><span className="text-otu-navy/70">Validation:</span> <strong>Passed</strong> ({active.version.summary.records} exam records, {active.version.summary.unique_students} students)</p>
          </div>
        ) : (
          <Notice tone="warn" title="No schedule is published">
            Students currently see “not available”. <Link className="underline" href="/upload/">Upload a schedule</Link> to begin.
          </Notice>
        )}
      </Panel>

      {active && can(state, "download") ? (
        <Panel title="Update the schedule">
          <DownloadActive />
        </Panel>
      ) : null}

      {counts ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard label="Students in active schedule" value={counts.unique_students} hint={`${counts.records} exam records`} tone="ok" />
          <StatCard label="Incomplete records" value={counts.incomplete_rows} hint="Shown with “Not provided”" tone={counts.incomplete_rows ? "warn" : "ok"} />
          <StatCard label="Students asked to see staff" value={counts.students_needing_staff} hint="Conflicting or contradictory entries" tone={counts.students_needing_staff ? "warn" : "ok"} />
          <StatCard label="Unresolved room mappings" value={counts.unresolved_locations} hint={`${counts.unresolved_exams} exams not shown on the map`} tone={counts.unresolved_locations ? "warn" : "ok"} />
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <StatCard label="Drafts ready to publish" value={data.drafts_ready} tone={data.drafts_ready ? "info" : "ok"} />
        <StatCard label="Drafts that could not be used" value={data.drafts_rejected} tone={data.drafts_rejected ? "bad" : "ok"} />
      </div>

      <Panel title="Recent activity">
        {data.recent_activity.length === 0 ? (
          <p className="text-otu-navy/70">No activity yet.</p>
        ) : (
          <ol className="divide-y divide-otu-line">
            {data.recent_activity.map((a, i) => (
              <li key={`${a.at}-${i}`} className="flex flex-wrap gap-x-4 py-2">
                <span className="w-44 text-sm text-otu-navy/70">{formatDateTime(a.at)}</span>
                <span className="font-medium">{a.label}</span>
                <span className="text-sm text-otu-navy/70">by {a.actor}</span>
                {a.reason ? <span className="text-sm italic">“{a.reason}”</span> : null}
              </li>
            ))}
          </ol>
        )}
      </Panel>
    </div>
  );
}

export default function Home() {
  return (
    <PortalShell>
      <Dashboard />
    </PortalShell>
  );
}
