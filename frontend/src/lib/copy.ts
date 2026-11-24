/**
 * Every student-facing sentence in one place.
 *
 * The three marked "verbatim" must match the backend's wording exactly
 * (backend/app/schedule/models.py) and the approved requirements.
 */

export const NOT_PROVIDED = "Not provided"; // verbatim
export const SEE_STAFF = "Please see Test Centre staff for assistance."; // verbatim
export const NOT_FOUND =
  "No exam information found. Please see Test Centre staff for assistance."; // verbatim

export const INCOMPLETE_NUMBER = "Please enter all nine digits of your student number.";
export const INVALID_NUMBER = "Please enter a valid nine-digit student number.";
export const UNAVAILABLE =
  "Exam information is not available right now. Please see Test Centre staff.";
export const NETWORK_ERROR =
  "We couldn't reach the exam information service. Please try again or see Test Centre staff.";
export const LOOKING_UP = "Looking up your exam…";
export const PRIVACY_NOTE = "Your information is displayed only for your session.";

export function rateLimited(seconds: number): string {
  const unit = seconds === 1 ? "second" : "seconds";
  return `The kiosk is busy. Please wait ${seconds} ${unit} and try again, or see Test Centre staff.`;
}
