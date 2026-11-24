"use client";

import { api } from "@/lib/api";
import { useLoad } from "@/lib/useLoad";

import { LocationTable } from "./DraftReport";
import { Badge, Loading, Notice, PageHeader, Panel, StatCard } from "./ui";

/** Read-only. Room mappings and walking routes are changed only through an approved
 *  on-site verification workflow (docs/map-verification.md), never from this page. */
export function RoomsView() {
  const { data, error, loading } = useLoad(api.rooms);
  if (loading) return <Loading />;
  if (error || !data) return <Notice tone="bad">{error}</Notice>;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Room mapping status"
        description="Which rooms the kiosk map recognises and which still need on-site verification. Read-only."
      />
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard label="Rooms on the map" value={data.rooms.length} />
        <StatCard label="Walking routes verified" value={data.routes_verified} tone={data.routes_verified ? "ok" : "warn"} />
        <StatCard label="Routes awaiting on-site verification" value={data.routes_pending} tone="warn" />
      </div>
      <Notice tone="info" title="Why are there no walking arrows yet?">
        The supplied floor map shows rooms and corridors but not doors. Students see their room
        highlighted; arrows appear only after Test Centre staff verify each route on site.
      </Notice>
      {data.active_schedule_locations.length > 0 ? (
        <Panel>
          <LocationTable locations={data.active_schedule_locations} />
        </Panel>
      ) : null}
      <Panel title="Spreadsheet wording awaiting verification">
        {data.unverified_aliases.length === 0 ? (
          <p>None.</p>
        ) : (
          <ul className="list-disc pl-6">
            {data.unverified_aliases.map((a) => (
              <li key={a.text}>{a.text}</li>
            ))}
          </ul>
        )}
      </Panel>
      <Panel title="Known rooms">
        <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {data.rooms.map((r) => (
            <li key={r.place_id} className="flex flex-wrap items-center gap-2 rounded-xl border border-otu-line p-3">
              <span className="font-semibold">{r.place_id}</span>
              {r.route_verified ? (
                <Badge tone="ok">Route verified</Badge>
              ) : (
                <Badge tone="warn">Needs on-site check</Badge>
              )}
              {r.aliases.length > 1 ? (
                <span className="w-full text-sm text-otu-navy/70">
                  Also matches: {r.aliases.filter((a) => a.text !== r.place_id).map((a) => a.text).join(", ")}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}
