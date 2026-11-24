"use client";

import { useEffect, useRef, type ReactNode } from "react";

import { ACCENT, SECONDARY } from "./ui";

/**
 * Accessible confirmation using the native <dialog> element (focus trapping and Escape
 * handling come from the browser). Nothing happens until "Confirm" is pressed.
 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  busy,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", ""); // test environments without <dialog> support
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby="confirm-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
      className="w-[min(32rem,92vw)] rounded-2xl border border-otu-line p-0 backdrop:bg-otu-navy/50"
    >
      <div className="p-6">
        <h2 id="confirm-title" className="text-xl font-bold text-otu-navy">
          {title}
        </h2>
        <div className="mt-3 text-otu-navy">{children}</div>
        <div className="mt-6 flex justify-end gap-3">
          <button type="button" className={SECONDARY} onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button type="button" className={ACCENT} onClick={onConfirm} disabled={busy}>
            {busy ? "Working…" : confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
