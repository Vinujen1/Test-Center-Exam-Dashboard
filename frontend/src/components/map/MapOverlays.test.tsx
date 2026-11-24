import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SHA_LEVEL_3_PLAN } from "@/lib/map/shaLevel3";

import { RoomHighlight, RouteArrows, arrowPlacements } from "./MapOverlays";

const svg = (children: React.ReactNode) => render(<svg>{children}</svg>);

describe("overlays", () => {
  it("highlights exactly the measured outline of the room", () => {
    const place = SHA_LEVEL_3_PLAN.places.find((p) => p.id === "SHA 356")!;
    svg(<RoomHighlight place={place} />);
    const rect = screen.getByTestId("room-highlight").querySelector("rect")!;
    expect(rect.getAttribute("x")).toBe("908");
    expect(rect.getAttribute("y")).toBe("608");
    expect(rect.getAttribute("width")).toBe("191");
    expect(rect.getAttribute("height")).toBe("139");
  });

  it("points each arrow along its own segment and ends with an arrow", () => {
    const points = [
      { x: 0, y: 0 },
      { x: 0, y: 100 }, // down
      { x: -200, y: 100 }, // then left
    ];
    expect(arrowPlacements(points)).toEqual([
      { x: 0, y: 50, angle: 90 },
      { x: -100, y: 100, angle: 180 },
      { x: -200, y: 100, angle: 180 },
    ]);
  });

  it("verified routes are solid orange; review routes are dashed", () => {
    const route = {
      nodeIds: ["a", "b"],
      points: [
        { x: 0, y: 0 },
        { x: 300, y: 0 },
      ],
      length: 300,
    };
    const { unmount } = svg(<RouteArrows route={route} variant="verified" />);
    expect(screen.getByTestId("route").querySelector("[stroke-dasharray]")).toBeNull();
    expect(screen.getAllByTestId("route-arrow").length).toBeGreaterThan(0);
    unmount();

    svg(<RouteArrows route={route} variant="review" />);
    expect(screen.getByTestId("route").querySelector("[stroke-dasharray]")).not.toBeNull();
    expect(screen.getByTestId("route").querySelector("text")).toBeNull(); // never covers labels
  });
});
