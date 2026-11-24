"use client";

import { DraftsView } from "@/components/DraftsView";
import { PortalShell } from "@/components/PortalShell";

export default function DraftsPage() {
  return (
    <PortalShell>
      <DraftsView />
    </PortalShell>
  );
}
