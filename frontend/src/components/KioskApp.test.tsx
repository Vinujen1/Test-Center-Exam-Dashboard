/**
 * End-to-end behaviour of the kiosk UI with a mocked /api/v1/lookup.
 * Fake timers (including performance.now) drive the 60 s inactivity timeout.
 * All student numbers are synthetic (999xxxxxx).
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KioskApp } from "./KioskApp";

const NUMBER = "999200001";

type ExamJson = {
  course_code: string | null;
  course_title: string | null;
  start_time: string | null;
  end_time: string | null;
  location: { area: string; room: string | null } | null;
};

const MATH: ExamJson = {
  course_code: "MATH 1020U",
  course_title: "Calculus II",
  start_time: "09:00",
  end_time: "12:00",
  location: { area: "SHA 356", room: null },
};
const SOFE: ExamJson = {
  course_code: "SOFE 3980U",
  course_title: "Software Quality",
  start_time: "14:00",
  end_time: "17:00",
  location: { area: "SAS", room: "Room 345" },
};

function found(exams: ExamJson[], extra: Record<string, unknown> = {}) {
  return {
    status: "found",
    student_number: NUMBER,
    exams,
    needs_staff: false,
    message: null,
    ...extra,
  };
}

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** Let resolved promises and React updates run, without moving the clock. */
const flush = () => act(() => vi.advanceTimersByTimeAsync(0));
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

function enterDigits(digits: string) {
  for (const digit of digits) {
    fireEvent.click(screen.getByRole("button", { name: digit }));
  }
}

async function lookUp(digits = NUMBER) {
  enterDigits(digits);
  fireEvent.click(screen.getByRole("button", { name: /Find My Exam/ }));
  await flush();
}

const input = () => screen.getByLabelText("Student Number") as HTMLInputElement;

beforeEach(() => {
  vi.useFakeTimers({
    toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date", "performance"],
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("welcome screen", () => {
  it("matches the reference: branding, input, full keypad, primary button", () => {
    render(<KioskApp />);
    expect(screen.getByText("Ontario Tech University")).toBeInTheDocument();
    expect(screen.getByText("Exam Information")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
    for (const digit of "0123456789") {
      expect(screen.getByRole("button", { name: digit })).toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Clear student number" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete last digit" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Find My Exam/ })).toBeInTheDocument();
  });

  it("builds the number with the keypad, backspace and clear", () => {
    render(<KioskApp />);
    enterDigits("1234");
    expect(input().value).toBe("1234");
    fireEvent.click(screen.getByRole("button", { name: "Delete last digit" }));
    expect(input().value).toBe("123");
    fireEvent.click(screen.getByRole("button", { name: "Clear student number" }));
    expect(input().value).toBe("");
  });

  it("keeps every digit when keys are tapped faster than React re-renders", () => {
    render(<KioskApp />);
    act(() => {
      // All nine clicks inside ONE batch: a stale-closure bug would keep only the last digit.
      for (const digit of NUMBER) {
        screen.getByRole("button", { name: digit }).click();
      }
    });
    expect(input().value).toBe(NUMBER);
  });

  it("stops at nine digits and disables the digit keys", () => {
    render(<KioskApp />);
    enterDigits("9992000019");
    expect(input().value).toBe(NUMBER);
    expect(screen.getByRole("button", { name: "5" })).toBeDisabled();
  });

  it("accepts only ASCII digits from a physical keyboard or paste", () => {
    render(<KioskApp />);
    fireEvent.change(input(), { target: { value: "99a9-2９00 001xyz" } });
    expect(input().value).toBe("999200001");
  });

  it("explains an incomplete number without sending a request", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<KioskApp />);
    await lookUp("12345");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Please enter all nine digits of your student number.",
    );
    expect(input()).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("submits with the Enter key", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(found([MATH])));
    vi.stubGlobal("fetch", fetchMock);
    render(<KioskApp />);
    fireEvent.change(input(), { target: { value: NUMBER } });
    fireEvent.submit(input().form!);
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("lookup in progress", () => {
  it("shows loading, disables input, and ignores duplicate submissions", async () => {
    let resolve!: (r: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);
    render(<KioskApp />);
    enterDigits(NUMBER);
    const button = screen.getByRole("button", { name: /Find My Exam/ });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.submit(input().form!);
    await flush();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toHaveTextContent("Looking up your exam");
    expect(screen.getByRole("button", { name: /Searching/ })).toBeDisabled();
    expect(input()).toBeDisabled();

    resolve(json(found([MATH])));
    await flush();
    expect(screen.getByRole("heading", { name: "Your exam information" })).toBeInTheDocument();
  });

  it("gives up after 10 seconds with a friendly error", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener("abort", () =>
              reject(new DOMException("aborted", "AbortError")),
            );
          }),
      ),
    );
    render(<KioskApp />);
    await lookUp();
    await advance(10_000);
    expect(screen.getByRole("alert")).toHaveTextContent(/couldn't reach the exam information/);
    expect(screen.getByRole("button", { name: /Find My Exam/ })).toBeEnabled();
  });
});

describe("results screen", () => {
  it("shows only the permitted fields for one exam", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([SOFE]))));
    render(<KioskApp />);
    await lookUp();

    const band = screen.getAllByRole("definition")[0].closest("dl")!;
    const info = within(band);
    expect(info.getByText(NUMBER)).toBeInTheDocument();
    expect(info.getByText("SOFE 3980U")).toBeInTheDocument();
    expect(info.getByText("Software Quality")).toBeInTheDocument();
    expect(info.getByText("2:00 PM – 5:00 PM")).toBeInTheDocument();
    expect(info.getByText("SAS – Room 345")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /exams listed/ })).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Floor map/ })).toBeInTheDocument();
    expect(screen.getByRole("timer")).toHaveTextContent("1:00");
    expect(document.body.textContent).not.toMatch(/Seat|Name|Accommodation|Instructor/);
  });

  it("shows 'Not provided' and the staff message for missing information", async () => {
    const empty: ExamJson = {
      course_code: null,
      course_title: null,
      start_time: null,
      end_time: null,
      location: null,
    };
    const body = found([empty], {
      needs_staff: true,
      message: "Please see Test Centre staff for assistance.",
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body)));
    render(<KioskApp />);
    await lookUp();

    expect(screen.getAllByText("Not provided")).toHaveLength(3); // code, title, time
    // banner + room card + map status: nothing is highlighted or routed
    expect(screen.getAllByText("Please see Test Centre staff for assistance.")).toHaveLength(3);
    expect(screen.queryByTestId("room-highlight")).not.toBeInTheDocument();
    expect(screen.queryByTestId("route")).not.toBeInTheDocument();
    expect(screen.getAllByRole("alert")[0]).toHaveTextContent("Please see Test Centre staff");
  });

  it("keeps a valid start time when the end time is missing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(json(found([{ ...MATH, start_time: "12:00", end_time: null }]))),
    );
    render(<KioskApp />);
    await lookUp();
    expect(screen.getByText("12:00 PM – Not provided")).toBeInTheDocument();
  });

  it("lets the student choose between several exams without assuming one", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH, SOFE]))));
    render(<KioskApp />);
    await lookUp();

    const group = screen.getByRole("group", { name: /You have 2 exams listed/ });
    const [first, second] = within(group).getAllByRole("button");
    expect(first).toHaveTextContent("Exam 1: MATH 1020U · 9:00 AM");
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("SHA 356")).toBeInTheDocument();

    fireEvent.click(second);
    expect(second).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("SAS – Room 345")).toBeInTheDocument();
    expect(screen.queryByText("SHA 356")).not.toBeInTheDocument();
  });

  it("shows the staff message for conflicting records", async () => {
    const conflict = found([MATH, { ...MATH, location: { area: "Test Center", room: "Room 2" } }], {
      needs_staff: true,
      message: "Please see Test Centre staff for assistance.",
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(conflict)));
    render(<KioskApp />);
    await lookUp();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Please see Test Centre staff for assistance.",
    );
    expect(screen.getByRole("group", { name: /2 exams listed/ })).toBeInTheDocument();
  });
});

describe("floor map navigation", () => {
  const highlighted = () => screen.queryByTestId("room-highlight")?.getAttribute("data-place");
  const mapStatus = () => screen.getByTestId("map-status");

  it("highlights SHA 356 and explains that walking directions are not yet verified", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();
    expect(highlighted()).toBe("SHA 356");
    expect(screen.queryByTestId("route")).not.toBeInTheDocument(); // no unverified arrows
    expect(mapStatus()).toHaveTextContent("Walking directions to this room have not been verified");
  });

  it("highlights the Test Centre (SHA 344) for 'Test Center' exams", async () => {
    const exam = { ...MATH, location: { area: "Test Center", room: "Room 2" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([exam]))));
    render(<KioskApp />);
    await lookUp();
    expect(highlighted()).toBe("SHA 344");
  });

  it("moves or clears the highlight when the student switches exams", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH, SOFE]))));
    render(<KioskApp />);
    await lookUp();
    expect(highlighted()).toBe("SHA 356");

    const group = screen.getByRole("group", { name: /exams listed/ });
    fireEvent.click(within(group).getAllByRole("button")[1]); // SOFE: "SAS - Room 345"
    // The SAS alias is not verified yet: no highlight may remain from the previous exam.
    expect(highlighted()).toBeUndefined();
    expect(mapStatus()).toHaveTextContent("Please see Test Centre staff for assistance.");

    fireEvent.click(within(group).getAllByRole("button")[0]);
    expect(highlighted()).toBe("SHA 356");
  });

  it("never highlights an unknown room", async () => {
    const exam = { ...MATH, location: { area: "U Class", room: "Room 12" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([exam]))));
    render(<KioskApp />);
    await lookUp();
    expect(highlighted()).toBeUndefined();
    expect(screen.getByText("U Class – Room 12")).toBeInTheDocument(); // info still shown
    expect(screen.getByRole("img", { name: /Floor map/ })).toBeInTheDocument(); // map kept
  });

  it("step-free option says so honestly when no step-free route is confirmed", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();
    const toggle = screen.getByRole("button", { name: "Step-free route" });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(mapStatus()).toHaveTextContent("A step-free route to this room has not been verified");
    expect(screen.queryByTestId("route")).not.toBeInTheDocument();
  });

  it("resets map zoom when switching exams", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH, SOFE]))));
    render(<KioskApp />);
    await lookUp();
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByTestId("floor-map-layer").style.transform).toContain("scale(1.5)");
    const group = screen.getByRole("group", { name: /exams listed/ });
    fireEvent.click(within(group).getAllByRole("button")[1]);
    expect(screen.getByTestId("floor-map-layer").style.transform).toMatch(/scale\(1\)$/);
  });
});

describe("errors on the welcome screen", () => {
  it.each([
    [
      "not found",
      json({ status: "not_found", student_number: NUMBER, exams: [], needs_staff: true, message: "x" }),
      "No exam information found. Please see Test Centre staff for assistance.",
    ],
    [
      "invalid (422)",
      json({ detail: "x" }, 422),
      "Please enter a valid nine-digit student number.",
    ],
    [
      "rate limited (429)",
      json({ detail: "x" }, 429, { "Retry-After": "10" }),
      "The kiosk is busy. Please wait 10 seconds and try again, or see Test Centre staff.",
    ],
    [
      "unavailable (503)",
      json({ detail: "x" }, 503),
      "Exam information is not available right now. Please see Test Centre staff.",
    ],
    ["server error (500)", json({ detail: "x" }, 500), "couldn't reach the exam information"],
    ["unexpected body", json({ hello: "world" }), "couldn't reach the exam information"],
  ])("%s", async (_label, response, message) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
    render(<KioskApp />);
    await lookUp();
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
    expect(input().value).toBe(NUMBER); // kept so the student can correct it
  });

  it("network failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<KioskApp />);
    await lookUp();
    expect(screen.getByRole("alert")).toHaveTextContent(/couldn't reach/);
  });

  it("clears the error as soon as the student edits the number", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ detail: "x" }, 503)));
    render(<KioskApp />);
    await lookUp();
    fireEvent.click(screen.getByRole("button", { name: "Delete last digit" }));
    expect(screen.getByRole("alert")).not.toHaveTextContent(/./);
  });
});

describe("session clearing", () => {
  it("Back to Check-In clears everything immediately", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();
    fireEvent.click(screen.getByRole("button", { name: /Back to Check-In/ }));

    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
    expect(input().value).toBe("");
    expect(document.body.textContent).not.toContain(NUMBER);
    expect(document.body.textContent).not.toContain("MATH 1020U");
  });

  it("returns to the welcome screen after 60 seconds without interaction", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();

    await advance(4_000);
    expect(screen.getByRole("timer")).toHaveTextContent("0:56");
    await advance(55_000);
    expect(screen.getByRole("timer")).toHaveTextContent("0:01");
    expect(screen.getByText("Touch the screen to keep viewing.")).toBeInTheDocument();
    await advance(1_000);

    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
    expect(document.body.textContent).not.toContain(NUMBER);
  });

  it("any touch or key press restarts the countdown", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();

    await advance(50_000);
    fireEvent.pointerDown(document.body);
    await advance(250);
    expect(screen.getByRole("timer")).toHaveTextContent("1:00");
    await advance(50_000);
    fireEvent.keyDown(document.body, { key: "Tab" });
    await advance(50_000);
    expect(screen.getByRole("heading", { name: "Your exam information" })).toBeInTheDocument();
    await advance(10_000);
    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
  });

  it("clears a half-typed number after 60 seconds on the welcome screen", async () => {
    render(<KioskApp />);
    enterDigits("9992");
    await advance(60_000);
    expect(input().value).toBe("");
  });

  it("never shows a stale response that arrives after the session ended", async () => {
    let resolve!: (r: Response) => void;
    let signal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        signal = init.signal ?? undefined;
        return new Promise<Response>((r) => (resolve = r));
      }),
    );
    render(<KioskApp />);
    await lookUp();

    // The 10 s request timeout is not reached yet; end the session another way.
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(signal?.aborted).toBe(true);

    resolve(json(found([MATH]))); // the old response finally arrives
    await flush();
    expect(screen.getByRole("heading", { name: "Welcome to the Test Centre" })).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("MATH 1020U");
    expect(input().value).toBe("");
  });

  it("clears results when the page is hidden (back/forward cache)", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH]))));
    render(<KioskApp />);
    await lookUp();
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(document.body.textContent).not.toContain(NUMBER);
  });
});

describe("privacy", () => {
  it("never writes to storage, the URL, history, or the console", async () => {
    const consoleSpies = (["log", "info", "warn", "error", "debug"] as const).map((method) =>
      vi.spyOn(console, method),
    );
    const startUrl = window.location.href;
    const startHistory = window.history.length;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(found([MATH, SOFE]))));

    render(<KioskApp />);
    await lookUp();
    fireEvent.click(screen.getByRole("button", { name: /Back to Check-In/ }));

    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(window.location.href).toBe(startUrl);
    expect(window.location.href).not.toContain(NUMBER);
    expect(window.history.length).toBe(startHistory);
    for (const spy of consoleSpies) {
      expect(JSON.stringify(spy.mock.calls)).not.toContain(NUMBER);
    }
  });
});
