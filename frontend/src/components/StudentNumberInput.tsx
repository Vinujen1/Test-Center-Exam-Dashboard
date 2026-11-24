"use client";

import { forwardRef } from "react";

import { STUDENT_NUMBER_LENGTH, sanitizeStudentNumber } from "@/lib/studentNumber";

type Props = {
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  errorId?: string; // id of the error message, for aria-describedby
  invalid: boolean;
};

/**
 * The large student-number field.
 *
 * - Physical keyboards work (accessibility), but every change is passed through
 *   sanitizeStudentNumber, so only ASCII digits can ever appear (also on paste).
 * - inputMode="none" stops the Windows touch keyboard from covering the on-screen
 *   keypad; the keypad is the touch input method.
 * - Autocomplete, autocorrect and spellcheck are off: nothing about the number is
 *   remembered or suggested to the next student.
 */
export const StudentNumberInput = forwardRef<HTMLInputElement, Props>(function StudentNumberInput(
  { value, onChange, disabled, errorId, invalid },
  ref,
) {
  return (
    <div>
      <label htmlFor="student-number" className="block text-xl font-semibold">
        Student Number
      </label>
      <p id="student-number-hint" className="sr-only">
        Enter your nine-digit student number using the keypad or keyboard.
      </p>
      <input
        ref={ref}
        id="student-number"
        type="text"
        inputMode="none"
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        maxLength={STUDENT_NUMBER_LENGTH}
        value={value}
        disabled={disabled}
        aria-invalid={invalid}
        aria-describedby={invalid && errorId ? `student-number-hint ${errorId}` : "student-number-hint"}
        onChange={(event) => onChange(sanitizeStudentNumber(event.target.value))}
        placeholder="•••••••••"
        className="mt-2 w-full rounded-2xl border-2 border-otu-line bg-white px-6 py-4 text-center font-mono text-4xl font-semibold tracking-[0.3em] text-otu-navy placeholder:text-otu-navy/25 focus:border-otu-blue focus:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/30 disabled:opacity-60 aria-[invalid=true]:border-otu-orange sm:text-5xl"
      />
    </div>
  );
});
