import { describe, expect, it, vi } from "vitest";

import { ApiError, fetchHealth, lookupStudent, parseLookupResponse } from "./api";

const FOUND = {
  status: "found",
  student_number: "999200001",
  exams: [
    {
      course_code: "MATH 1020U",
      course_title: "Calculus II",
      start_time: "09:00",
      end_time: "12:00",
      location: { area: "SHA 356", room: null },
    },
  ],
  needs_staff: false,
  message: null,
};

describe("lookupStudent", () => {
  it("POSTs the number in a JSON body to the relative URL, never in the URL", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(FOUND));
    vi.stubGlobal("fetch", fetchMock);

    await expect(lookupStudent("999200001")).resolves.toEqual({ kind: "found", response: FOUND });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/lookup");
    expect(init.method).toBe("POST");
    expect(init.cache).toBe("no-store");
    expect(JSON.parse(init.body as string)).toEqual({ student_number: "999200001" });
  });

  it("maps not_found to its own outcome", async () => {
    const body = { ...FOUND, status: "not_found", exams: [], needs_staff: true, message: "x" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(body)));
    await expect(lookupStudent("999200001")).resolves.toEqual({ kind: "not_found" });
  });

  it.each([
    [422, { kind: "invalid" }],
    [503, { kind: "unavailable" }],
    [500, { kind: "error" }],
  ])("maps HTTP %i", async (status, expected) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "x" }, status)));
    await expect(lookupStudent("999200001")).resolves.toEqual(expected);
  });

  it("reads Retry-After on 429", async () => {
    const response = new Response(JSON.stringify({ detail: "x" }), {
      status: 429,
      headers: { "Retry-After": "20" },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
    await expect(lookupStudent("999200001")).resolves.toEqual({
      kind: "rate_limited",
      retryAfterSeconds: 20,
    });
  });

  it("falls back to a safe delay when Retry-After is missing or junk", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 429 })));
    await expect(lookupStudent("999200001")).resolves.toEqual({
      kind: "rate_limited",
      retryAfterSeconds: 10,
    });
  });

  it("treats a network failure as an error outcome", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(lookupStudent("999200001")).resolves.toEqual({ kind: "error" });
  });

  it("re-throws aborts so a reset can ignore them", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new DOMException("x", "AbortError")));
    await expect(lookupStudent("999200001")).rejects.toMatchObject({ name: "AbortError" });
  });

  it("never shows a response for a different student number", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ ...FOUND, student_number: "999200002" })),
    );
    await expect(lookupStudent("999200001")).resolves.toEqual({ kind: "error" });
  });

  it("rejects a non-JSON 200 body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>", { status: 200 })));
    await expect(lookupStudent("999200001")).resolves.toEqual({ kind: "error" });
  });
});

describe("parseLookupResponse", () => {
  it("drops unexpected extra fields instead of passing them to the UI", () => {
    const parsed = parseLookupResponse({
      ...FOUND,
      student_name: "should never be shown",
      exams: [{ ...FOUND.exams[0], seat: "Seat 7" }],
    });
    expect(parsed).toEqual(FOUND);
    expect(JSON.stringify(parsed)).not.toMatch(/Seat|should never/);
  });

  it.each([
    ["bad status", { ...FOUND, status: "maybe" }],
    ["short number", { ...FOUND, student_number: "12345" }],
    ["bad time", { ...FOUND, exams: [{ ...FOUND.exams[0], start_time: "9am" }] }],
    ["bad location", { ...FOUND, exams: [{ ...FOUND.exams[0], location: { room: "x" } }] }],
    ["exams not a list", { ...FOUND, exams: {} }],
    ["needs_staff not boolean", { ...FOUND, needs_staff: "yes" }],
  ])("rejects %s", (_label, body) => {
    expect(parseLookupResponse(body)).toBeUndefined();
  });

  it("accepts nulls everywhere the API allows them", () => {
    const empty = {
      course_code: null,
      course_title: null,
      start_time: null,
      end_time: null,
      location: null,
    };
    expect(parseLookupResponse({ ...FOUND, exams: [empty] })?.exams[0]).toEqual(empty);
  });
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("fetchHealth", () => {
  it("calls the relative /api/health URL without caching", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok", version: "0.1.0" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchHealth()).resolves.toEqual({ status: "ok", version: "0.1.0" });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/health"); // same origin: never an absolute host
    expect(init.cache).toBe("no-store");
  });

  it("raises ApiError with the HTTP status on a server error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "x" }, 503)));

    await expect(fetchHealth()).rejects.toMatchObject({ name: "ApiError", status: 503 });
  });

  it("rejects a response with an unexpected shape", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ status: "maybe" })));

    await expect(fetchHealth()).rejects.toThrow("unexpected response");
  });

  it("rejects a non-JSON body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>", { status: 200 })));

    await expect(fetchHealth()).rejects.toBeInstanceOf(ApiError);
  });

  it("reports an unreachable service as ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(fetchHealth()).rejects.toThrow("unreachable");
  });

  it("re-throws aborts unchanged so callers can ignore them", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new DOMException("aborted", "AbortError")),
    );

    await expect(fetchHealth()).rejects.toMatchObject({ name: "AbortError" });
  });
});
