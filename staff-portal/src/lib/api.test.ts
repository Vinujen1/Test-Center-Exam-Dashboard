/** Every API response, including the workbook download, reaches the session listener. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, setSessionListener } from "./api";

function respond(status: number) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve({
        status,
        ok: status >= 200 && status < 300,
        headers: new Headers(),
        json: () => Promise.resolve({ detail: "x" }),
        blob: () => Promise.resolve(new Blob()),
      } as unknown as Response),
    ),
  );
}

afterEach(() => setSessionListener(null));

describe("session listener", () => {
  it("reports 401 as unauthorized, for JSON calls and the workbook download", async () => {
    const listener = { onUnauthorized: vi.fn(), onActivity: vi.fn() };
    setSessionListener(listener);
    respond(401);
    await expect(api.dashboard()).rejects.toMatchObject({ status: 401 });
    await expect(api.downloadActiveWorkbook()).rejects.toMatchObject({ status: 401 });
    expect(listener.onUnauthorized).toHaveBeenCalledTimes(2);
    expect(listener.onActivity).not.toHaveBeenCalled();
  });

  it("reports success as activity, timed from when the request was sent", async () => {
    const listener = { onUnauthorized: vi.fn(), onActivity: vi.fn() };
    setSessionListener(listener);
    respond(200);
    const before = Date.now();
    await api.dashboard();
    expect(listener.onActivity).toHaveBeenCalledTimes(1);
    const sentAt = listener.onActivity.mock.calls[0][0] as number;
    expect(sentAt).toBeGreaterThanOrEqual(before);
    expect(sentAt).toBeLessThanOrEqual(Date.now());
  });

  it("reports nothing for other failures (they are not activity, nor an ended session)", async () => {
    const listener = { onUnauthorized: vi.fn(), onActivity: vi.fn() };
    setSessionListener(listener);
    for (const status of [403, 404, 409, 500]) {
      respond(status);
      await expect(api.dashboard()).rejects.toMatchObject({ status });
    }
    expect(listener.onUnauthorized).not.toHaveBeenCalled();
    expect(listener.onActivity).not.toHaveBeenCalled();
  });
});

describe("Microsoft sign-out address check", () => {
  it("accepts only Microsoft's own sign-out page over HTTPS", async () => {
    const { isMicrosoftSignOutUrl } = await import("./api");
    expect(
      isMicrosoftSignOutUrl(
        "https://login.microsoftonline.com/00000000-0000-4000-8000-000000000001/oauth2/v2.0/logout",
      ),
    ).toBe(true);
    for (const url of [
      "http://login.microsoftonline.com/t/oauth2/v2.0/logout",
      "https://login.microsoftonline.com.evil.example/t/oauth2/v2.0/logout",
      "https://evil.example/oauth2/v2.0/logout",
      "javascript:alert(1)",
      "/sign-in/",
    ]) {
      expect(isMicrosoftSignOutUrl(url)).toBe(false);
    }
  });
});
