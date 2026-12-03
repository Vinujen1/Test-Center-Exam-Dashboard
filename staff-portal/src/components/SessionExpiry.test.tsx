/**
 * Phase 7B step 2: session warning and expiry handling in the staff portal.
 * Fake timers drive the clock (30 minutes pass instantly); fetch is mocked per route.
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/",
}));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

import { api } from "@/lib/api";
import { SessionProvider } from "@/lib/session";

import { PortalShell } from "./PortalShell";

const MIN = 60_000;
type Call = { path: string; method: string; headers: Record<string, string> };
let calls: Call[];
let routes: Record<string, (call: Call) => { status: number; body?: unknown }>;

function session(idle: number, expires: number, csrf = "csrf-1") {
  return {
    identity: "dev-admin",
    display_name: "Test Admin (development)",
    roles: ["ExamSchedule.Admin"],
    permissions: ["view", "stage", "validate", "publish", "rollback", "download"],
    csrf_token: csrf,
    auth_mode: "dev-session",
    idle_timeout_seconds: 1800,
    idle_expires_in_seconds: idle,
    expires_in_seconds: expires,
  };
}

function fakeFetch(input: string, init: RequestInit = {}) {
  const call: Call = {
    path: input.replace("/api/v1", ""),
    method: init.method ?? "GET",
    headers: (init.headers ?? {}) as Record<string, string>,
  };
  calls.push(call);
  const route = routes[`${call.method} ${call.path}`];
  const { status, body } = route ? route(call) : { status: 404, body: { detail: "Not found." } };
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    headers: new Headers(),
    json: () => Promise.resolve(body ?? null),
    blob: () => Promise.resolve(new Blob()),
  } as unknown as Response);
}

const dialog = () => within(screen.getByRole("dialog"));

const sent = (method: string, path: string) =>
  calls.filter((c) => c.method === method && c.path === path);

/** Let pending promises (fetch, setState) settle, then move the fake clock. */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function Secret() {
  return (
    <div>
      <p>Secret draft data</p>
      <button type="button" onClick={() => void api.dashboard().catch(() => undefined)}>
        Load dashboard
      </button>
    </div>
  );
}

async function renderPortal() {
  render(
    <SessionProvider>
      <PortalShell>
        <Secret />
      </PortalShell>
    </SessionProvider>,
  );
  await advance(0);
  expect(screen.getByText("Secret draft data")).toBeInTheDocument();
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  calls = [];
  replace.mockReset();
  routes = {
    "GET /auth/session": () => ({ status: 200, body: session(1800, 28800) }),
    "POST /auth/logout": () => ({ status: 204 }),
    "GET /dashboard": () => ({ status: 200, body: {} }),
  };
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("session expiry warning", () => {
  it("appears 2 minutes before the idle timeout, not earlier", async () => {
    await renderPortal();
    await advance(28 * MIN - 1000);
    expect(screen.queryByText("Are you still there?")).not.toBeInTheDocument();
    await advance(1000);
    expect(screen.getByText("Are you still there?")).toBeInTheDocument();
    expect(screen.getByText("2:00")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stay signed in" })).toBeInTheDocument();
    expect(dialog().getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("Stay signed in refreshes the idle deadline through the backend", async () => {
    await renderPortal();
    await advance(28 * MIN);
    const before = sent("GET", "/auth/session").length;
    fireEvent.click(screen.getByRole("button", { name: "Stay signed in" }));
    await advance(0);
    expect(sent("GET", "/auth/session")).toHaveLength(before + 1); // a real server request
    expect(screen.queryByText("Are you still there?")).not.toBeInTheDocument();
    await advance(27 * MIN);
    expect(screen.queryByText("Are you still there?")).not.toBeInTheDocument();
    await advance(1 * MIN);
    expect(screen.getByText("Are you still there?")).toBeInTheDocument();
  });

  it("Stay signed in cannot go past the 8-hour limit", async () => {
    // Signed in long ago: 31 min 40 s left in total, so the idle deadline is not capped yet.
    routes["GET /auth/session"] = () => ({ status: 200, body: session(1800, 1900) });
    await renderPortal();
    await advance(28 * MIN);
    // The server caps the refreshed idle deadline at the absolute limit (220 s left).
    routes["GET /auth/session"] = () => ({ status: 200, body: session(220, 220) });
    fireEvent.click(screen.getByRole("button", { name: "Stay signed in" }));
    await advance(0);
    expect(screen.queryByText("Are you still there?")).not.toBeInTheDocument();
    await advance(100_000); // 2 minutes before the absolute limit
    expect(screen.getByText("Your session is ending")).toBeInTheDocument();
    expect(screen.getByText(/maximum session length/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stay signed in" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out now" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    await advance(2 * MIN);
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
  });

  it("shows the final warning at once when the 8-hour limit is near", async () => {
    routes["GET /auth/session"] = () => ({ status: 200, body: session(100, 100) });
    await renderPortal();
    await advance(1000);
    expect(screen.getByText("Your session is ending")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stay signed in" })).not.toBeInTheDocument();
  });

  it("Sign out from the warning ends the session on the server", async () => {
    await renderPortal();
    await advance(28 * MIN);
    fireEvent.click(dialog().getByRole("button", { name: "Sign out" }));
    await advance(0);
    const logout = sent("POST", "/auth/logout");
    expect(logout).toHaveLength(1);
    expect(logout[0].headers["X-CSRF-Token"]).toBe("csrf-1");
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
  });
});

describe("session expiry", () => {
  it("at the idle deadline: ends the server session, clears data, returns to sign-in", async () => {
    await renderPortal();
    await advance(30 * MIN);
    const logout = sent("POST", "/auth/logout");
    expect(logout).toHaveLength(1);
    expect(logout[0].headers["X-CSRF-Token"]).toBe("csrf-1");
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
    // The CSRF token is gone from memory: later requests cannot carry it.
    await act(async () => {
      await api.validate("d-x").catch(() => undefined);
    });
    expect(sent("POST", "/drafts/d-x/validate")[0].headers["X-CSRF-Token"]).toBeUndefined();
  });

  it("any 401 from any API call ends the session the same way", async () => {
    await renderPortal();
    routes["GET /dashboard"] = () => ({ status: 401, body: { detail: "Your session has ended." } });
    fireEvent.click(screen.getByRole("button", { name: "Load dashboard" }));
    await advance(0);
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
  });

  it("a 401 on Stay signed in ends the session", async () => {
    await renderPortal();
    await advance(28 * MIN);
    routes["GET /auth/session"] = () => ({ status: 401, body: { detail: "Ended." } });
    fireEvent.click(screen.getByRole("button", { name: "Stay signed in" }));
    await advance(0);
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
  });

  it("successful requests count as activity", async () => {
    await renderPortal();
    await advance(20 * MIN);
    fireEvent.click(screen.getByRole("button", { name: "Load dashboard" }));
    await advance(0);
    await advance(8 * MIN); // 28 min after sign-in, 8 after the request
    expect(screen.queryByText("Are you still there?")).not.toBeInTheDocument();
    await advance(20 * MIN); // 28 min after the request
    expect(screen.getByText("Are you still there?")).toBeInTheDocument();
  });

  it("failed requests do not count as activity", async () => {
    await renderPortal();
    routes["GET /dashboard"] = () => ({ status: 500, body: { detail: "Something went wrong." } });
    await advance(20 * MIN);
    fireEvent.click(screen.getByRole("button", { name: "Load dashboard" }));
    await advance(8 * MIN);
    expect(screen.getByText("Are you still there?")).toBeInTheDocument();
  });

  it("a signed-out visitor is sent to sign-in without an expiry message state", async () => {
    routes["GET /auth/session"] = () => ({ status: 401, body: { detail: "Please sign in." } });
    render(
      <SessionProvider>
        <PortalShell>
          <Secret />
        </PortalShell>
      </SessionProvider>,
    );
    await advance(0);
    expect(screen.queryByText("Secret draft data")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/sign-in/");
    expect(sent("POST", "/auth/logout")).toHaveLength(0);
  });
});
