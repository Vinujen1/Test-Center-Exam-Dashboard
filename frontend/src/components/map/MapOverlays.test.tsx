import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SHA_LEVEL_3_PLAN } from "@/lib/map/shaLevel3";

import {
  DestinationLabel,
  MIN_TAG_FONT,
  RoomHighlight,
  RouteArrows,
  arrowPlacements,
  destinationTag,
  mergeStraightRuns,
  trimStart,
} from "./MapOverlays";
import { findRoute } from "@/lib/map/route";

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

  it("puts the YOUR ROOM tag inside every room, in its top band, readable size", () => {
    const rooms = SHA_LEVEL_3_PLAN.places.filter((p) => p.kind === "room");
    for (const place of rooms) {
      const o = place.outline;
      const t = destinationTag(o);
      expect(t.x >= o.x && t.x + t.width <= o.x + o.width, `${place.id} width`).toBe(true);
      // Top band only: printed room names sit in the middle of the room.
      expect(t.y >= o.y && t.y + t.height <= o.y + o.height * 0.4, `${place.id} height`).toBe(true);
    }
    // Every room gets a readable tag except the narrow SHA 341, which gets none.
    const tagged = rooms.filter((p) => destinationTag(p.outline).fontSize >= MIN_TAG_FONT);
    expect(rooms.filter((p) => !tagged.includes(p)).map((p) => p.id)).toEqual(["SHA 341"]);
    const narrow = SHA_LEVEL_3_PLAN.places.find((p) => p.id === "SHA 341")!;
    const { container } = svg(<DestinationLabel place={narrow} />);
    expect(container.querySelector("[data-testid=destination-label]")).toBeNull();
    const place = SHA_LEVEL_3_PLAN.places.find((p) => p.id === "SHA 356")!;
    svg(<DestinationLabel place={place} />);
    expect(screen.getByTestId("destination-label")).toHaveTextContent("YOUR ROOM");
  });

  it("points each arrow along its own segment; the last one stops just before the end marker", () => {
    const points = [
      { x: 0, y: 0 },
      { x: 0, y: 100 }, // down
      { x: -200, y: 100 }, // then left
    ];
    expect(arrowPlacements(points)).toEqual([
      { x: 0, y: 50, angle: 90 },
      { x: -100, y: 100, angle: 180 },
      { x: -171, y: 100, angle: 180 }, // 29 px before (-200, 100), still pointing left
    ]);
  });

  it("highlights an AREA (SAS Hallway) as a dashed region, a room as a solid outline", () => {
    const area = SHA_LEVEL_3_PLAN.places.find((p) => p.id === "SAS HALLWAY")!;
    const { unmount } = svg(<RoomHighlight place={area} />);
    expect(screen.getByTestId("room-highlight")).toHaveAttribute("data-kind", "area");
    expect(screen.getByTestId("room-highlight").querySelector("rect")).toHaveAttribute("stroke-dasharray");
    unmount();
    const room = SHA_LEVEL_3_PLAN.places.find((p) => p.id === "SHA 356")!;
    svg(<RoomHighlight place={room} />);
    expect(screen.getByTestId("room-highlight").querySelector("rect")).not.toHaveAttribute("stroke-dasharray");
  });

  it("the drawn line starts outside the ring around the printed 'here' marker", () => {
    for (const target of ["classroom-1003", "east-entrance", "sas-1055"]) {
      const route = findRoute(SHA_LEVEL_3_PLAN, "kiosk", target, { verifiedOnly: false, stepFreeOnly: false })!;
      const start = route.points[0]; // pin tip (1254, 768); ring centre 26 px above, r 38
      const first = trimStart(route.points)[0];
      expect(Math.hypot(first.x - start.x, first.y - (start.y - 26)), target).toBeGreaterThanOrEqual(41.9);
      expect(trimStart(route.points).at(-1), target).toEqual(route.points.at(-1)); // end untouched
    }
  });

  it("SAS route arrows point up the walkway, then left into the hallway", () => {
    const route = findRoute(SHA_LEVEL_3_PLAN, "kiosk", "sas-1055", { verifiedOnly: false, stepFreeOnly: false })!;
    const angles = arrowPlacements(mergeStraightRuns(trimStart(route.points))).map((a) => a.angle);
    expect(angles[0]).toBe(-90); // first arrow: north (up the screen)
    expect(angles.at(-1)).toBe(180); // last arrow: west, into the hallway
    expect(new Set(angles)).toEqual(new Set([-90, 180])); // only up or left: no diagonals, no back-tracking
  });

  it("arrowheads never bunch up: straight runs are merged, heads at least 60 px apart", () => {
    const all = { verifiedOnly: false, stepFreeOnly: false };
    for (const target of ["classroom-1003", "classroom-428", "east-entrance", "sas-1055"]) {
      const route = findRoute(SHA_LEVEL_3_PLAN, "kiosk", target, all)!;
      const heads = arrowPlacements(mergeStraightRuns(trimStart(route.points)));
      for (let i = 1; i < heads.length; i++) {
        const gap = Math.hypot(heads[i].x - heads[i - 1].x, heads[i].y - heads[i - 1].y);
        expect(gap, `${target} arrow ${i}`).toBeGreaterThanOrEqual(60);
      }
    }
    expect(mergeStraightRuns([{ x: 0, y: 0 }, { x: 0, y: 50 }, { x: 0, y: 90 }, { x: -40, y: 90 }])).toEqual([
      { x: 0, y: 0 },
      { x: 0, y: 90 },
      { x: -40, y: 90 },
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
    expect(screen.getByTestId("route-end")).toHaveAttribute("cx", "300"); // clear arrival point
    unmount();

    svg(<RouteArrows route={route} variant="review" />);
    expect(screen.getByTestId("route").querySelector("[stroke-dasharray]")).not.toBeNull();
    expect(screen.getByTestId("route").querySelector("text")).toBeNull(); // never covers labels
  });
});
