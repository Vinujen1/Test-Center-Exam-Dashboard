/**
 * Typed client for the STAFF API (same origin: /api/v1/...).
 *
 * - The session cookie is HttpOnly: this code never sees or stores it.
 * - Every state-changing request carries the CSRF token from /auth/session.
 * - Errors become ApiError with the server's staff-friendly `detail` text.
 * - Nothing is cached or written to browser storage.
 */

export type Summary = {
  sheet_name: string;
  data_rows: number;
  records: number;
  unique_students: number;
  unmatchable_rows: number;
  incomplete_rows: number;
  students_needing_staff: number;
  issue_counts: Record<string, number>;
};
export type Issue = { row: number; code: string; category: string; column: string | null };
export type LocationUse = { label: string; exams: number; status: string };
export type Draft = {
  draft_id: string;
  state: "imported" | "validated" | "rejected" | "published";
  ready_to_publish: boolean;
  original_filename: string;
  size_bytes: number;
  created_at: string;
  created_by: string;
  validated_at: string | null;
  summary: Summary | null;
  rejection: { code: string; message: string } | null;
  issues: Issue[];
  issues_truncated: boolean;
  locations: LocationUse[];
  published_version_id: string | null;
};
export type DraftListItem = Pick<
  Draft,
  "draft_id" | "state" | "ready_to_publish" | "original_filename" | "created_at"
> & { records: number | null };
export type Version = {
  version_id: string;
  original_filename: string;
  sha256: string;
  published_at: string;
  published_by: string;
  reason: string;
  is_active: boolean;
  summary: Summary;
  locations: LocationUse[];
};
export type Active = {
  version: Version;
  activated_at: string;
  activated_by: string;
  action: string;
  reason: string;
  previous_version_id: string | null;
};
export type Dashboard = {
  active: Active | null;
  active_problem: string | null;
  counts: {
    records: number;
    unique_students: number;
    incomplete_rows: number;
    unmatchable_rows: number;
    students_needing_staff: number;
    unresolved_locations: number;
    unresolved_exams: number;
  } | null;
  drafts_ready: number;
  drafts_rejected: number;
  recent_activity: {
    at: string;
    event: string;
    label: string;
    actor: string;
    draft_id: string | null;
    version_id: string | null;
    reason: string | null;
  }[];
};
export type Session = {
  identity: string;
  display_name: string;
  roles: string[];
  permissions: string[];
  csrf_token: string | null;
  auth_mode: string;
};
export type Rooms = {
  rooms: {
    place_id: string;
    aliases: { text: string; verified: boolean }[];
    route_verified: boolean;
  }[];
  unverified_aliases: { text: string; verified: boolean }[];
  active_schedule_locations: LocationUse[];
  routes_verified: number;
  routes_pending: number;
};

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const GENERIC = "Something went wrong. Please try again or contact IT.";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let csrfToken: string | null = null;
export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

type Options = {
  method?: string;
  json?: unknown;
  body?: BodyInit;
  headers?: Record<string, string>;
};

async function request<T>(path: string, options: Options = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  if (options.json !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers,
      body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new ApiError("The staff server could not be reached. Please check it is running.", 0);
  }
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data && typeof data.detail === "string"
        ? data.detail
        : GENERIC;
    throw new ApiError(detail, response.status);
  }
  return data as T;
}

export const api = {
  session: () => request<Session>("/auth/session"),
  devLogin: (identity: string) =>
    request<Session>("/auth/dev-login", { method: "POST", json: { identity } }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  dashboard: () => request<Dashboard>("/dashboard"),
  drafts: () => request<DraftListItem[]>("/drafts"),
  draft: (id: string) => request<Draft>(`/drafts/${encodeURIComponent(id)}`),
  upload: (file: File) =>
    request<Draft>("/drafts", {
      method: "POST",
      body: file,
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Upload-Filename": encodeURIComponent(file.name),
      },
    }),
  validate: (id: string) =>
    request<Draft>(`/drafts/${encodeURIComponent(id)}/validate`, { method: "POST" }),
  publish: (id: string, reason: string) =>
    request<Version>(`/drafts/${encodeURIComponent(id)}/publish`, {
      method: "POST",
      json: { confirm: true, reason },
    }),
  active: () => request<Active | null>("/active"),
  versions: () => request<Version[]>("/versions"),
  rollback: (id: string, reason: string) =>
    request<Active>(`/versions/${encodeURIComponent(id)}/rollback`, {
      method: "POST",
      json: { confirm: true, reason },
    }),
  rooms: () => request<Rooms>("/rooms"),
};
