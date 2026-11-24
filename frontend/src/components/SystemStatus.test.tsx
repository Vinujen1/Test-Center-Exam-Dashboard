import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SystemStatus } from "./SystemStatus";

function stubFetch(response: Response | Error) {
  const mock =
    response instanceof Error
      ? vi.fn().mockRejectedValue(response)
      : vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", mock);
}

describe("<SystemStatus />", () => {
  it("shows a loading state first, then the online state", async () => {
    stubFetch(new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), { status: 200 }));

    render(<SystemStatus />);

    expect(screen.getByRole("status")).toHaveTextContent("Checking kiosk service");
    expect(await screen.findByText("Kiosk service online (v0.1.0)")).toBeInTheDocument();
  });

  it("tells the student to contact staff when the service is down", async () => {
    stubFetch(new TypeError("Failed to fetch"));

    render(<SystemStatus />);

    expect(await screen.findByRole("status")).toHaveTextContent(
      /unreachable\. Please contact Test Centre staff/,
    );
  });

  it("never writes to browser storage", async () => {
    stubFetch(new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), { status: 200 }));

    render(<SystemStatus />);
    await screen.findByText(/online/);

    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
});
