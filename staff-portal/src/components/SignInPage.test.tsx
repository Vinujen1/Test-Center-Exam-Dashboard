/** The sign-in page explains WHY the user is there after a session ends. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { SessionState } from "@/lib/session";

let state: SessionState = { status: "expired" };
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));
vi.mock("@/lib/session", () => ({
  useSession: () => ({ state, refresh: vi.fn() }),
}));

import SignInPage from "@/app/sign-in/page";

describe("sign-in page", () => {
  it("shows a session-expired message after expiry, with sign-in still available", () => {
    state = { status: "expired" };
    render(<SignInPage />);
    expect(screen.getByText("Your session has ended")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in as Test Staff" })).toBeInTheDocument();
  });

  it("shows no expiry message to someone who was simply signed out", () => {
    state = { status: "signed-out" };
    render(<SignInPage />);
    expect(screen.queryByText("Your session has ended")).not.toBeInTheDocument();
  });
});
