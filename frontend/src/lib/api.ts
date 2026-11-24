/**
 * Typed client for the kiosk's FastAPI backend.
 *
 * Every call uses a RELATIVE URL ("/api/..."): in production the page and the
 * API share one origin; in development `next dev` proxies /api to FastAPI.
 * Responses are never cached and never written to browser storage.
 *
 * TypeScript types vanish at runtime, so every JSON body is VALIDATED before use:
 * a malformed or unexpected response becomes an error, never a half-rendered screen.
 */

export type HealthResponse = {
  status: "ok";
  version: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function isHealthResponse(value: unknown): value is HealthResponse {
  return isRecord(value) && value.status === "ok" && typeof value.version === "string";
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  let response: Response;
  try {
    response = await fetch("/api/health", {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new ApiError("Kiosk service is unreachable");
  }

  if (!response.ok) {
    throw new ApiError("Kiosk service returned an error", response.status);
  }

  const body: unknown = await response.json().catch(() => null);
  if (!isHealthResponse(body)) {
    throw new ApiError("Kiosk service sent an unexpected response");
  }
  return body;
}

// ===================================================================== lookup
// Mirrors backend/app/api/lookup.py (LocationOut, ExamOut, LookupResponse) exactly.

export type ExamLocation = {
  area: string;
  room: string | null;
};

export type Exam = {
  course_code: string | null;
  course_title: string | null;
  start_time: string | null; // "HH:MM", 24-hour
  end_time: string | null;
  location: ExamLocation | null;
};

export type LookupResponse = {
  status: "found" | "not_found";
  student_number: string;
  exams: Exam[];
  needs_staff: boolean;
  message: string | null;
};

/** Every way a lookup can end, as data: the UI switches on `kind`. */
export type LookupOutcome =
  | { kind: "found"; response: LookupResponse }
  | { kind: "not_found" }
  | { kind: "invalid" } // HTTP 422
  | { kind: "rate_limited"; retryAfterSeconds: number } // HTTP 429
  | { kind: "unavailable" } // HTTP 503
  | { kind: "error" }; // network failure, timeout, or anything unexpected

const TIME = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
const STUDENT_NUMBER = /^[0-9]{9}$/;

const isNullableString = (v: unknown): v is string | null => v === null || typeof v === "string";
const isNullableTime = (v: unknown): v is string | null =>
  v === null || (typeof v === "string" && TIME.test(v));

function parseLocation(value: unknown): ExamLocation | null | undefined {
  if (value === null) return null;
  if (!isRecord(value) || typeof value.area !== "string" || !isNullableString(value.room)) {
    return undefined;
  }
  return { area: value.area, room: value.room };
}

function parseExam(value: unknown): Exam | undefined {
  if (!isRecord(value)) return undefined;
  const location = parseLocation(value.location);
  if (
    location === undefined ||
    !isNullableString(value.course_code) ||
    !isNullableString(value.course_title) ||
    !isNullableTime(value.start_time) ||
    !isNullableTime(value.end_time)
  ) {
    return undefined;
  }
  // Copy only the known fields: anything extra the server might send is dropped.
  return {
    course_code: value.course_code,
    course_title: value.course_title,
    start_time: value.start_time,
    end_time: value.end_time,
    location,
  };
}

/** Validate a 200 body. Returns undefined if anything is off. */
export function parseLookupResponse(value: unknown): LookupResponse | undefined {
  if (!isRecord(value)) return undefined;
  if (value.status !== "found" && value.status !== "not_found") return undefined;
  if (typeof value.student_number !== "string" || !STUDENT_NUMBER.test(value.student_number)) {
    return undefined;
  }
  if (typeof value.needs_staff !== "boolean" || !isNullableString(value.message)) return undefined;
  if (!Array.isArray(value.exams)) return undefined;
  const exams = value.exams.map(parseExam);
  if (exams.some((exam) => exam === undefined)) return undefined;
  return {
    status: value.status,
    student_number: value.student_number,
    exams: exams as Exam[],
    needs_staff: value.needs_staff,
    message: value.message,
  };
}

const DEFAULT_RETRY_SECONDS = 10;

function retryAfterSeconds(response: Response): number {
  const seconds = Number.parseInt(response.headers.get("Retry-After") ?? "", 10);
  if (!Number.isFinite(seconds) || seconds < 1) return DEFAULT_RETRY_SECONDS;
  return Math.min(seconds, 300); // the backend caps cooldowns well below this
}

/**
 * POST /api/v1/lookup. Resolves with an outcome for every HTTP result.
 * Rejects ONLY with an AbortError (the caller cancelled), so callers can ignore it.
 */
export async function lookupStudent(
  studentNumber: string,
  signal?: AbortSignal,
): Promise<LookupOutcome> {
  let response: Response;
  try {
    response = await fetch("/api/v1/lookup", {
      method: "POST", // the number travels in the body, never in the URL
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ student_number: studentNumber }),
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    return { kind: "error" };
  }

  switch (response.status) {
    case 200: {
      const body: unknown = await response.json().catch(() => null);
      const parsed = parseLookupResponse(body);
      // A response for a different number than the one we sent is never shown.
      if (parsed === undefined || parsed.student_number !== studentNumber) {
        return { kind: "error" };
      }
      return parsed.status === "found" ? { kind: "found", response: parsed } : { kind: "not_found" };
    }
    case 422:
      return { kind: "invalid" };
    case 429:
      return { kind: "rate_limited", retryAfterSeconds: retryAfterSeconds(response) };
    case 503:
      return { kind: "unavailable" };
    default:
      return { kind: "error" };
  }
}
