/**
 * Client-side student-number rules. They mirror the backend's
 * `normalize_student_number` (exactly nine ASCII digits) so the kiosk can refuse
 * bad input before sending anything. The backend still validates independently:
 * the browser is never the security boundary.
 */

export const STUDENT_NUMBER_LENGTH = 9;

/** Keep only ASCII 0-9 (not other scripts' digits) and cap the length. */
export function sanitizeStudentNumber(raw: string): string {
  return raw.replace(/[^0-9]/g, "").slice(0, STUDENT_NUMBER_LENGTH);
}

export function isCompleteStudentNumber(value: string): boolean {
  return /^[0-9]{9}$/.test(value);
}
