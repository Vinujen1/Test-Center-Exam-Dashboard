"use client";

import Link from "next/link";
import { useRef, useState, type DragEvent } from "react";

import { MAX_UPLOAD_BYTES, api, type Draft } from "@/lib/api";
import { can, useSession } from "@/lib/session";

import { DraftReport } from "./DraftReport";
import { Loading, Notice, PageHeader, PRIMARY, SECONDARY } from "./ui";

type Step =
  | { kind: "idle" }
  | { kind: "uploading"; name: string }
  | { kind: "done"; draft: Draft }
  | { kind: "error"; message: string };

/** Quick checks in the browser for fast feedback; the server re-checks everything. */
export function checkFile(file: File): string | null {
  if (!file.name.toLowerCase().endsWith(".xlsx")) return "Please choose an Excel workbook (.xlsx).";
  if (file.size === 0) return "This file is empty.";
  if (file.size > MAX_UPLOAD_BYTES) return "This file is larger than the 10 MB limit.";
  return null;
}

export function Uploader() {
  const { state } = useSession();
  const input = useRef<HTMLInputElement>(null);
  const [step, setStep] = useState<Step>({ kind: "idle" });
  const [dragging, setDragging] = useState(false);
  const busy = step.kind === "uploading";

  const send = async (file: File) => {
    const problem = checkFile(file);
    if (problem) {
      setStep({ kind: "error", message: problem });
      return;
    }
    setStep({ kind: "uploading", name: file.name });
    try {
      setStep({ kind: "done", draft: await api.upload(file) });
    } catch (e) {
      setStep({ kind: "error", message: e instanceof Error ? e.message : "Upload failed." });
    } finally {
      if (input.current) input.current.value = "";
    }
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files[0];
    if (file && !busy) void send(file);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Upload Excel"
        description="Upload the exam schedule workbook. It is checked automatically and is NOT published until an administrator publishes it."
      />
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex flex-col items-center gap-3 rounded-3xl border-2 border-dashed p-10 text-center ${
          dragging ? "border-otu-blue bg-otu-sky" : "border-otu-line bg-white"
        }`}
      >
        <p className="text-lg font-semibold">Drag and drop the .xlsx file here</p>
        <p className="text-otu-navy/70">or</p>
        <label htmlFor="schedule-file" className="sr-only">
          Choose an Excel schedule file
        </label>
        <input
          ref={input}
          id="schedule-file"
          type="file"
          accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          className="sr-only"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void send(file);
          }}
        />
        <button
          type="button"
          className={PRIMARY}
          disabled={busy}
          onClick={() => input.current?.click()}
        >
          Choose file
        </button>
        <p className="text-sm text-otu-navy/70">
          Excel workbooks (.xlsx) up to 10 MB. Files with macros are refused.
        </p>
      </div>

      {step.kind === "uploading" ? <Loading label={`Uploading and checking ${step.name}…`} /> : null}
      {step.kind === "error" ? (
        <Notice tone="bad" title="Upload not accepted">
          {step.message}
        </Notice>
      ) : null}
      {step.kind === "done" ? (
        <div className="space-y-4">
          {step.draft.ready_to_publish ? (
            <Notice tone="ok" title="Checked: ready to publish">
              {can(state, "publish") ? (
                <>
                  Review the results below, then{" "}
                  <Link className="font-semibold underline" href="/publish/">
                    publish it
                  </Link>
                  .
                </>
              ) : (
                "An administrator can now review and publish it."
              )}
            </Notice>
          ) : null}
          <DraftReport draft={step.draft} />
          <button type="button" className={SECONDARY} onClick={() => setStep({ kind: "idle" })}>
            Upload another file
          </button>
        </div>
      ) : null}
    </div>
  );
}
