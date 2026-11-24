"use client";

import { BackspaceIcon } from "./icons";

type Props = {
  onDigit: (digit: string) => void;
  onBackspace: () => void;
  onClear: () => void;
  disabled: boolean;
  full: boolean; // nine digits entered: digit keys are disabled
};

const DIGIT_ROWS = [
  ["1", "2", "3"],
  ["4", "5", "6"],
  ["7", "8", "9"],
] as const;

const KEY =
  "flex min-h-16 items-center justify-center rounded-2xl border-2 border-otu-line bg-white text-3xl font-semibold text-otu-navy " +
  "transition-colors active:bg-otu-sky focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 " +
  "disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-[4.5rem]";

/** On-screen numeric keypad, laid out like the reference (Clear, 0, Backspace on the last row). */
export function StudentKeypad({ onDigit, onBackspace, onClear, disabled, full }: Props) {
  return (
    <div role="group" aria-label="Number keypad" className="grid grid-cols-3 gap-3">
      {DIGIT_ROWS.flat().map((digit) => (
        <button
          key={digit}
          type="button"
          className={KEY}
          disabled={disabled || full}
          onClick={() => onDigit(digit)}
        >
          {digit}
        </button>
      ))}
      <button
        type="button"
        className={`${KEY} text-2xl`}
        disabled={disabled}
        onClick={onClear}
        aria-label="Clear student number"
      >
        Clear
      </button>
      <button
        type="button"
        className={KEY}
        disabled={disabled || full}
        onClick={() => onDigit("0")}
      >
        0
      </button>
      <button
        type="button"
        className={KEY}
        disabled={disabled}
        onClick={onBackspace}
        aria-label="Delete last digit"
      >
        <BackspaceIcon className="h-9 w-9" />
      </button>
    </div>
  );
}
