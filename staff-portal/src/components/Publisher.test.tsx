/**
 * Publishing a much smaller schedule needs an explicit acknowledgement, and the
 * acknowledgement is sent to the server (which enforces it again). Synthetic data only.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Draft, DraftListItem } from "@/lib/api";

const publish = vi.fn();
const draftFor = vi.fn();
const list: DraftListItem[] = [
  {
    draft_id: "d-20261201T090000Z-aaaaaaaa",
    state: "validated",
    source: "folder",
    ready_to_publish: true,
    original_filename: "half-export.xlsx",
    created_at: "2026-12-01T09:00:00Z",
    records: 4,
    warnings: 1,
    errors: 0,
    significant_drop: true,
  },
];

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  api: {
    drafts: () => Promise.resolve(list),
    draft: (id: string) => draftFor(id),
    publish: (...args: unknown[]) => publish(...args),
  },
}));
vi.mock("@/lib/session", () => ({
  useSession: () => ({ state: { status: "signed-in" } }),
  can: () => true,
}));

import { Publisher } from "./Publisher";

function draft(significantDrop: boolean): Draft {
  return {
    ...list[0],
    size_bytes: 1000,
    created_by: "incoming-folder",
    validated_at: "2026-12-01T09:00:01Z",
    rejection: null,
    issues: [],
    issues_truncated: false,
    locations: [{ label: "SHA 356", exams: 4, status: "mapped" }],
    published_version_id: null,
    summary: {
      sheet_name: "Sheet1",
      data_rows: 4,
      records: 4,
      unique_students: 4,
      unmatchable_rows: 0,
      incomplete_rows: 0,
      students_needing_staff: 0,
      issue_counts: {},
      comparison: {
        active_version_id: "v-20261130T090000Z-bbbbbbbb",
        active_students: 30,
        active_records: 30,
        students_kept: 4,
        students_added: 0,
        students_removed: 26,
        records_delta: -26,
        significant_drop: significantDrop,
      },
    },
  };
}

async function choose() {
  render(<Publisher />);
  fireEvent.click(await screen.findByRole("radio"));
  return screen.findByRole("button", { name: /Publish to kiosk/ });
}

beforeEach(() => {
  publish.mockReset().mockResolvedValue({ version_id: "v-x", original_filename: "half-export.xlsx" });
  draftFor.mockReset();
});

describe("<Publisher /> significant-drop guard", () => {
  it("blocks publishing until the administrator ticks the acknowledgement", async () => {
    draftFor.mockResolvedValue(draft(true));
    const button = await choose();
    expect(screen.getByText("Much smaller than the active schedule")).toBeInTheDocument();
    expect(button).toBeDisabled();

    fireEvent.click(screen.getByRole("checkbox", { name: /much smaller/ }));
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Yes, publish", hidden: true }));
    });
    await waitFor(() => expect(publish).toHaveBeenCalled());
    expect(publish).toHaveBeenCalledWith(list[0].draft_id, "", true); // acknowledgement sent
  });

  it("a normal-sized schedule needs no acknowledgement and sends none", async () => {
    draftFor.mockResolvedValue(draft(false));
    const button = await choose();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Yes, publish", hidden: true }));
    });
    await waitFor(() => expect(publish).toHaveBeenCalledWith(list[0].draft_id, "", false));
  });
});
