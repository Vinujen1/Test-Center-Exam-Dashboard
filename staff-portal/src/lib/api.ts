/**
 * Typed client for the STAFF API (same origin: /api/v1/...).
 *
 * - The session cookie is HttpOnly: this code never sees or stores it.
 * - Every state-changing request carries the CSRF token from /auth/session.
 * - Errors become ApiError with the server's staff-friendly `detail` text.
 * - EVERY response is reported to the session listener: 401 -> the session has ended
 *   (one handling path for the whole portal); success -> server-side activity.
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
  comparison: Comparison | null;
};
/** New draft vs. the active schedule. Counts only. */
export type Comparison = {
  active_version_id: string;
  active_students: number;
  active_records: number;
  students_kept: number;
  students_added: number;
  students_removed: number;
  records_delta: number;
  significant_drop: boolean;
};
/** What the incoming-folder importer did with one file. */
export type FolderImport = {
  file: string;
  size: number;
  status:
    | "draft_created"
    | "duplicate"
    | "refused"
    | "error"
    | "published"
    | "scheduled"
    | "no_new_records"
    | "conflict"
    | "past_date"
    // data/uploads (imported for today by the Student Dashboard)
    | "rejected"
    | "detected"
    | "waiting"
    | "processing"
    | "retrying"
    | "published_unconfirmed"
    | "failed";
  detail: string;
  draft_id: string | null;
  at: string;
  exam_date: string | null; // automatic dated imports only (YYYY-MM-DD)
  version_id: string | null;
};
export type Issue = { row: number; code: string; category: string; column: string | null };
export type LocationUse = { label: string; exams: number; status: string };
export type Draft = {
  draft_id: string;
  state: "imported" | "validated" | "rejected" | "published";
  source: "folder" | "portal" | "cli" | null;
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
  "draft_id" | "state" | "source" | "ready_to_publish" | "original_filename" | "created_at"
> & { records: number | null; warnings: number; errors: number; significant_drop: boolean };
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
  // Remaining session lifetime in whole seconds, measured by the server (null when the
  // caller has no cookie session). The server enforces both limits on every request.
  idle_timeout_seconds: number | null;
  idle_expires_in_seconds: number | null;
  expires_in_seconds: number | null;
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

/** Set by SessionProvider. `sentAt` is when the request LEFT the browser, so the local
 * idle estimate errs early (the server refreshed its deadline on arrival, a little later). */
export type SessionListener = {
  onUnauthorized: () => void;
  onActivity: (sentAt: number) => void;
};
let sessionListener: SessionListener | null = null;
export function setSessionListener(listener: SessionListener | null) {
  sessionListener = listener;
}
function report(response: Response, sentAt: number) {
  if (response.status === 401) sessionListener?.onUnauthorized();
  else if (response.ok) sessionListener?.onActivity(sentAt);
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
  const sentAt = Date.now();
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
  report(response, sentAt);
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

/** Which sign-in the server offers ("none" = sign-in not configured). */
export type AuthOptions = { mode: "none" | "development" | "entra" };
/** Entra logout also returns Microsoft's sign-out page (development: no body). */
export type LogoutResult = { sign_out_url: string | null } | undefined;

/** Microsoft sign-in is a FULL-PAGE navigation (never fetch): the server redirects to
 * Microsoft and back; no Microsoft token ever reaches this code. */
export const MICROSOFT_SIGN_IN_URL = "/api/v1/auth/login";

/** Only ever navigate to Microsoft's own sign-out page. */
export function isMicrosoftSignOutUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (
      parsed.protocol === "https:" &&
      parsed.hostname === "login.microsoftonline.com" &&
      parsed.pathname.endsWith("/oauth2/v2.0/logout")
    );
  } catch {
    return false;
  }
}

export const api = {
  session: () => request<Session>("/auth/session"),
  authOptions: () => request<AuthOptions>("/auth/options"),
  devLogin: (identity: string) =>
    request<Session>("/auth/dev-login", { method: "POST", json: { identity } }),
  logout: () => request<LogoutResult>("/auth/logout", { method: "POST" }),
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
  publish: (id: string, reason: string, acknowledgeDrop = false) =>
    request<Version>(`/drafts/${encodeURIComponent(id)}/publish`, {
      method: "POST",
      json: { confirm: true, reason, acknowledge_drop: acknowledgeDrop },
    }),
  imports: () => request<FolderImport[]>("/imports"),
  /**
   * Download the ACTIVE approved workbook from the local staff API (never cached:
   * the server sends no-store). Saved through the browser's normal download prompt.
   */
  downloadActiveWorkbook: async (): Promise<void> => {
    let response: Response;
    const sentAt = Date.now();
    try {
      response = await fetch("/api/v1/active/workbook", {
        credentials: "same-origin",
        cache: "no-store",
      });
    } catch {
      throw new ApiError("The staff server could not be reached. Please check it is running.", 0);
    }
    report(response, sentAt);
    if (!response.ok) {
      const data: unknown = await response.json().catch(() => null);
      const detail =
        data && typeof data === "object" && "detail" in data && typeof data.detail === "string"
          ? data.detail
          : GENERIC;
      throw new ApiError(detail, response.status);
    }
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "schedule.xlsx";
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url); // the file lives only in the user's Downloads folder
  },
  active: () => request<Active | null>("/active"),
  versions: () => request<Version[]>("/versions"),
  rollback: (id: string, reason: string) =>
    request<Active>(`/versions/${encodeURIComponent(id)}/rollback`, {
      method: "POST",
      json: { confirm: true, reason },
    }),
  rooms: () => request<Rooms>("/rooms"),
};
