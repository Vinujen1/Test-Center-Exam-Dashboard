/**
 * Incoming-folder results in the portal: detected files and their status are visible,
 * a report opens from a folder entry, and Refresh fetches the latest results (manual, so
 * it never keeps an idle session alive). Synthetic data only.
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Draft, DraftListItem, FolderImport } from "@/lib/api";

const drafts = vi.fn<() => Promise<DraftListItem[]>>();
const imports = vi.fn<() => Promise<FolderImport[]>>();
const draft = vi.fn<(id: string) => Promise<Draft>>();

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  api: {
    drafts: () => drafts(),
    imports: () => imports(),
    draft: (id: string) => draft(id),
  },
}));
vi.mock("@/lib/session", () => ({
  useSession: () => ({ state: { status: "signed-in" } }),
  can: () => true,
}));

import { DraftsView } from "./DraftsView";

const DRAFT_ID = "d-20261201T090000Z-aaaaaaaa";
const listItem: DraftListItem = {
  draft_id: DRAFT_ID,
  state: "validated",
  source: "folder",
  ready_to_publish: true,
  original_filename: "day1.xlsx",
  created_at: "2026-12-01T09:00:00Z",
  records: 6,
  warnings: 0,
  errors: 0,
  significant_drop: false,
};
const imported: FolderImport = {
  file: "day1.xlsx",
  size: 9000,
  status: "draft_created",
  detail: "validated",
  draft_id: DRAFT_ID,
  at: "2026-12-01T09:00:00Z",
  exam_date: null,
  version_id: null,
};
const rejectedDraft: FolderImport = {
  file: "bad-layout.xlsx",
  size: 5000,
  status: "draft_created",
  detail: "rejected",
  draft_id: "d-20261201T090200Z-bbbbbbbb",
  at: "2026-12-01T09:02:00Z",
  exam_date: null,
  version_id: null,
};
const refused: FolderImport = {
  file: "broken.xlsx",
  size: 200,
  status: "refused",
  detail: "not_xlsx",
  draft_id: null,
  at: "2026-12-01T09:01:00Z",
  exam_date: null,
  version_id: null,
};

async function renderView() {
  render(<DraftsView />);
  await act(async () => {});
}

beforeEach(() => {
  drafts.mockReset().mockResolvedValue([listItem]);
  imports.mockReset().mockResolvedValue([imported, refused]);
  draft.mockReset().mockResolvedValue({
    ...listItem,
    size_bytes: 9000,
    created_by: "incoming-folder",
    validated_at: "2026-12-01T09:00:01Z",
    rejection: null,
    issues: [],
    issues_truncated: false,
    locations: [],
    published_version_id: null,
    summary: {
      sheet_name: "Sheet1",
      data_rows: 6,
      records: 6,
      unique_students: 6,
      unmatchable_rows: 0,
      incomplete_rows: 0,
      students_needing_staff: 0,
      issue_counts: {},
      comparison: null,
    },
  } as unknown as Draft);
});

describe("incoming folder results", () => {
  it("shows each detected file with its status, without opening anything", async () => {
    await renderView();
    const panel = screen.getByText(/Incoming folder activity/).closest("details");
    expect(panel).toHaveAttribute("open");
    const scoped = within(panel as HTMLElement);
    expect(scoped.getByText("day1.xlsx")).toBeInTheDocument();
    expect(scoped.getByText("Draft created")).toBeInTheDocument();
    expect(scoped.getByText("Checked: ready for review")).toBeInTheDocument();
    expect(scoped.getByText("broken.xlsx")).toBeInTheDocument();
    expect(scoped.getByText("Refused")).toBeInTheDocument();
    expect(scoped.getByText("Not an .xlsx workbook")).toBeInTheDocument();
    expect(scoped.getByText(/an administrator\s+must publish them/)).toBeInTheDocument();
    expect(scoped.getByText(/dated folder[\s\S]*published automatically/)).toBeInTheDocument();
  });

  it("marks a file that was checked and rejected as unusable, not as a success", async () => {
    imports.mockResolvedValue([rejectedDraft]);
    await renderView();
    const panel = within(screen.getByText(/Incoming folder activity/).closest("details") as HTMLElement);
    expect(panel.getByText("Cannot be used")).toBeInTheDocument();
    expect(panel.queryByText("Draft created")).not.toBeInTheDocument();
    expect(panel.getByText("Checked: this file cannot be used")).toBeInTheDocument();
  });

  it("opens the validation report from a folder entry; refused files have no report", async () => {
    await renderView();
    const panel = within(screen.getByText(/Incoming folder activity/).closest("details") as HTMLElement);
    expect(panel.getAllByRole("button", { name: /View report/ })).toHaveLength(1);
    fireEvent.click(panel.getByRole("button", { name: /View report.*day1.xlsx/ }));
    await act(async () => {});
    expect(draft).toHaveBeenCalledWith(DRAFT_ID);
    expect(screen.getByRole("region", { name: "Validation report" })).toBeInTheDocument();
  });

  it("Refresh fetches the latest drafts and folder results", async () => {
    await renderView();
    expect(drafts).toHaveBeenCalledTimes(1);
    expect(imports).toHaveBeenCalledTimes(1);
    imports.mockResolvedValue([
      { ...imported, file: "day2.xlsx", at: "2026-12-01T10:00:00Z" },
      imported,
      refused,
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await act(async () => {});
    expect(drafts).toHaveBeenCalledTimes(2);
    expect(imports).toHaveBeenCalledTimes(2);
    expect(screen.getByText("day2.xlsx")).toBeInTheDocument();
  });

  it("explains automatic dated imports in plain language", async () => {
    imports.mockResolvedValue([
      { ...imported, file: "day.xlsx", status: "published", detail: "added:3,duplicates:1", exam_date: "2026-12-10", version_id: "v-20261210T090000Z-cccccccc" },
      { ...imported, file: "next.xlsx", status: "scheduled", detail: "added:1,duplicates:0", exam_date: "2026-12-11", version_id: "v-20261210T090100Z-dddddddd" },
      { ...refused, file: "fix.xlsx", status: "conflict", detail: "changed_record:2", exam_date: "2026-12-10" },
      { ...refused, file: "old.xlsx", status: "past_date", detail: "", exam_date: "2026-12-01" },
    ]);
    await renderView();
    const panel = within(screen.getByText(/Incoming folder activity/).closest("details") as HTMLElement);
    expect(panel.getByText("Live now")).toBeInTheDocument();
    expect(panel.getByText("3 records added, 1 already in the schedule")).toBeInTheDocument();
    expect(panel.getAllByText("for exam day Dec 10, 2026")).toHaveLength(2);
    expect(panel.getByText("Scheduled")).toBeInTheDocument();
    expect(panel.getByText("Rejected: conflict")).toBeInTheDocument();
    expect(panel.getByText("2 records change an existing exam. Nothing was changed.")).toBeInTheDocument();
    expect(panel.getByText("Rejected: date has passed")).toBeInTheDocument();
  });

  it("does not poll on its own (polling would defeat the idle timeout)", async () => {
    vi.useFakeTimers();
    try {
      render(<DraftsView />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
      });
      expect(imports).toHaveBeenCalledTimes(1);
      expect(drafts).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
