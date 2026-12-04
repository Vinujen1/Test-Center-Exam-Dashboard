/** The sign-in page offers what the SERVER says (/auth/options) and explains why the
 * user is there (session ended, sign-in refused). */
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthOptions } from "@/lib/api";
import type { SessionState } from "@/lib/session";

let state: SessionState = { status: "expired" };
let options: Promise<AuthOptions> = Promise.resolve({ mode: "development" });
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));
vi.mock("@/lib/session", () => ({
  useSession: () => ({ state, refresh: vi.fn() }),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, api: { ...actual.api, authOptions: () => options } };
});

import SignInPage from "@/app/sign-in/page";

beforeEach(() => window.history.replaceState(null, "", "/sign-in/"));
afterEach(() => {
  options = Promise.resolve({ mode: "development" });
});

describe("sign-in page", () => {
  it("shows a session-expired message after expiry, with sign-in still available", async () => {
    state = { status: "expired" };
    render(<SignInPage />);
    expect(screen.getByText("Your session has ended")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Sign in as Test Staff" }),
    ).toBeInTheDocument();
  });

  it("shows no expiry message to someone who was simply signed out", async () => {
    state = { status: "signed-out" };
    render(<SignInPage />);
    await screen.findByRole("button", { name: "Sign in as Test Admin" });
    expect(screen.queryByText("Your session has ended")).not.toBeInTheDocument();
  });

  it("offers only Microsoft sign-in, as a full-page link to the server, under Entra", async () => {
    state = { status: "signed-out" };
    options = Promise.resolve({ mode: "entra" });
    render(<SignInPage />);
    const link = await screen.findByRole("link", { name: "Sign in with Microsoft" });
    expect(link).toHaveAttribute("href", "/api/v1/auth/login");
    expect(screen.queryByRole("button", { name: /Test (Staff|Admin)/ })).not.toBeInTheDocument();
  });

  it("explains a refused sign-in with a fixed message", async () => {
    state = { status: "signed-out" };
    options = Promise.resolve({ mode: "entra" });
    window.history.replaceState(null, "", "/sign-in/?error=signin_failed");
    render(<SignInPage />);
    expect(await screen.findByText("Sign-in did not complete")).toBeInTheDocument();
  });

  it("ignores unknown error codes in the address", async () => {
    state = { status: "signed-out" };
    options = Promise.resolve({ mode: "entra" });
    for (const code of ["<script>", "constructor", "toString"]) {
      window.history.replaceState(null, "", `/sign-in/?error=${encodeURIComponent(code)}`);
      const { unmount } = render(<SignInPage />);
      await screen.findByRole("link", { name: "Sign in with Microsoft" });
      expect(screen.queryByText("Sign-in did not complete")).not.toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      unmount();
    }
  });

  it("says sign-in is not configured when the server offers none", async () => {
    state = { status: "signed-out" };
    options = Promise.resolve({ mode: "none" });
    render(<SignInPage />);
    expect(await screen.findByText("Sign-in is not available")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in with Microsoft" })).not.toBeInTheDocument();
  });
});
