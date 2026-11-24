import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { SEE_STAFF } from "../copy";
import { DIRECTIONS_PENDING, STEP_FREE_PENDING, planNavigation } from "./navigation";
import { normalizeAlias, resolveDestination } from "./resolve";
import { findRoute, type Route } from "./route";
import { SHA_LEVEL_3_PLAN as PLAN } from "./shaLevel3";
import type { FloorPlan, Point, Rect } from "./types";

const loc = (area: string, room: string | null = null) => ({ area, room });

/** A copy of the real plan where staff have confirmed everything (for testing arrows). */
function verifiedPlan(stepFree: boolean | "unverified" = true): FloorPlan {
  return {
    ...PLAN,
    edges: PLAN.edges.map((e) => ({ ...e, verified: true, stepFree })),
    approaches: PLAN.approaches.map((a) => ({ ...a, verified: true })),
    aliases: PLAN.aliases.map((a) => ({ ...a, verified: true })),
  };
}

const inside = (p: Point, r: Rect) =>
  p.x >= r.x && p.x <= r.x + r.width && p.y >= r.y && p.y <= r.y + r.height;
const strictlyInside = (p: Point, r: Rect) =>
  p.x > r.x + 1 && p.x < r.x + r.width - 1 && p.y > r.y + 1 && p.y < r.y + r.height - 1;

/** Sample every segment every 5 px. */
function samples(route: Route): Point[] {
  const out: Point[] = [];
  for (let i = 1; i < route.points.length; i++) {
    const a = route.points[i - 1];
    const b = route.points[i];
    const steps = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / 5));
    for (let s = 0; s <= steps; s++) {
      out.push({ x: a.x + ((b.x - a.x) * s) / steps, y: a.y + ((b.y - a.y) * s) / steps });
    }
  }
  return out;
}

// ------------------------------------------------------------------ data integrity
describe("SHA Level 3 data", () => {
  it("every edge and approach references real nodes and places", () => {
    const nodeIds = new Set(PLAN.nodes.map((n) => n.id));
    const placeIds = new Set(PLAN.places.map((p) => p.id));
    for (const e of PLAN.edges) {
      expect(nodeIds.has(e.from) && nodeIds.has(e.to), `${e.from}->${e.to}`).toBe(true);
    }
    for (const a of PLAN.approaches) {
      expect(nodeIds.has(a.nodeId), a.nodeId).toBe(true);
      expect(placeIds.has(a.placeId), a.placeId).toBe(true);
    }
    for (const a of PLAN.aliases) expect(placeIds.has(a.placeId), a.text).toBe(true);
  });

  it("all geometry lies within the map image", () => {
    const image = { x: 0, y: 0, width: PLAN.imageWidth, height: PLAN.imageHeight };
    for (const p of PLAN.places) {
      const { x, y, width, height } = p.outline;
      expect(inside({ x, y }, image) && inside({ x: x + width, y: y + height }, image)).toBe(true);
    }
    for (const n of PLAN.nodes) expect(inside(n, image), n.id).toBe(true);
  });

  it("starts with NOTHING enabled for real directions (on-site verification pending)", () => {
    expect(PLAN.edges.every((e) => !e.verified)).toBe(true);
    expect(PLAN.approaches.every((a) => !a.verified)).toBe(true);
    expect(PLAN.edges.every((e) => e.stepFree === "unverified")).toBe(true);
  });

  it("matches shared/known-locations.json exactly (used by backend validation reports)", () => {
    // Tests run from frontend/; the shared file lives at the repository root.
    const file = resolve(process.cwd(), "..", "shared", "known-locations.json");
    const shared = JSON.parse(readFileSync(file, "utf-8")) as {
      aliases: { text: string; placeId: string; verified: boolean }[];
    };
    const key = (a: { text: string; placeId: string; verified: boolean }) =>
      `${normalizeAlias(a.text)}|${a.placeId}|${a.verified}`;
    expect(shared.aliases.map(key).sort()).toEqual(PLAN.aliases.map(key).sort());
  });

  it("no room outline overlaps a walkway", () => {
    for (const place of PLAN.places) {
      const { x, y, width, height } = place.outline;
      const centre = { x: x + width / 2, y: y + height / 2 };
      for (const w of PLAN.walkways) expect(strictlyInside(centre, w), place.id).toBe(false);
    }
  });
});

// ------------------------------------------------------------------ resolution
describe("resolveDestination", () => {
  it("normalises wording", () => {
    expect(normalizeAlias("  sha   356 ")).toBe("SHA 356");
    expect(normalizeAlias("Test-Center")).toBe("TEST CENTER");
  });

  it.each([
    [loc("SHA 356"), "SHA 356"],
    [loc("sha  356"), "SHA 356"],
    [loc("SHA 344"), "SHA 344"],
    [loc("Test Center"), "SHA 344"],
    [loc("Test Centre"), "SHA 344"],
    [loc("Test Center", "Room 2"), "SHA 344"], // a room inside the Test Centre: highlight the area
    [loc("SHA 313"), "SHA 313"],
    [loc("SHA 352"), "SHA 352"],
  ])("%o -> %s", (location, placeId) => {
    const result = resolveDestination(PLAN, location);
    expect(result.kind).toBe("resolved");
    expect(result.kind === "resolved" && result.place.id).toBe(placeId);
  });

  it("SAS Room 345 is NOT resolved until staff verify the alias", () => {
    expect(resolveDestination(PLAN, loc("SAS", "Room 345"))).toEqual({
      kind: "unverified",
      matched: "SAS ROOM 345",
    });
  });

  it("SAS Room 345 resolves to SHA 345 once the alias is verified", () => {
    const result = resolveDestination(verifiedPlan(), loc("SAS", "Room 345"));
    expect(result.kind === "resolved" && result.place.id).toBe("SHA 345");
  });

  it.each([
    loc("SAS"),
    loc("U Class", "Room 12"),
    loc("ZZZ 999"),
    loc("345"), // bare digits are never guessed to be "SHA 345"
    loc("SHA 999"),
    loc("Printer room"),
  ])("unknown location %o is never guessed", (location) => {
    expect(resolveDestination(PLAN, location)).toEqual({ kind: "unknown" });
  });

  it("missing location", () => {
    expect(resolveDestination(PLAN, null)).toEqual({ kind: "missing" });
  });
});

// ------------------------------------------------------------------ routing
describe("findRoute (Dijkstra)", () => {
  const all = { verifiedOnly: false, stepFreeOnly: false };

  it("finds the short way to SHA 356: along the corridor from the kiosk", () => {
    const route = findRoute(PLAN, "kiosk", "corridor-1003", all)!;
    expect(route.nodeIds).toEqual([
      "kiosk",
      "east-corridor",
      "corridor-1180",
      "corridor-1094",
      "corridor-1003",
    ]);
  });

  it("goes straight north from the kiosk to the Test Centre entrance (no doubling back)", () => {
    const route = findRoute(PLAN, "kiosk", "east-entrance", all)!;
    expect(route.nodeIds).toEqual(["kiosk", "east-entrance"]);
    const ys = route.points.map((p) => p.y);
    expect([...ys].sort((a, b) => b - a)).toEqual(ys); // y only decreases: always heading north
  });

  it("reaches the SAS hallway rooms via the west walkway", () => {
    const route = findRoute(PLAN, "kiosk", "hallway-1055", all)!;
    expect(route.nodeIds).toContain("west-corridor");
    expect(route.nodeIds).toContain("west-hallway");
    expect(route.nodeIds.at(-1)).toBe("hallway-1055");
  });

  it("returns null when only unverified edges exist and verification is required", () => {
    const strict = { verifiedOnly: true, stepFreeOnly: false };
    expect(findRoute(PLAN, "kiosk", "corridor-1003", strict)).toBeNull();
  });

  it("returns null for unknown nodes instead of crashing", () => {
    expect(findRoute(PLAN, "kiosk", "nowhere", all)).toBeNull();
  });

  it("picks the shorter of two possible paths (weights, not edge count)", () => {
    const plan: FloorPlan = {
      ...PLAN,
      nodes: [
        { id: "a", x: 0, y: 0 },
        { id: "b", x: 100, y: 0 },
        { id: "c", x: 0, y: 1000 },
        { id: "d", x: 50, y: 0 },
        { id: "e", x: 75, y: 0 },
      ],
      edges: [
        { from: "a", to: "c", verified: true, stepFree: true },
        { from: "c", to: "b", verified: true, stepFree: true }, // 2 edges, very long
        { from: "a", to: "d", verified: true, stepFree: true },
        { from: "d", to: "e", verified: true, stepFree: true },
        { from: "e", to: "b", verified: true, stepFree: true }, // 3 edges, short
      ],
    };
    expect(findRoute(plan, "a", "b", all)!.nodeIds).toEqual(["a", "d", "e", "b"]);
  });

  it("every route to every room stays inside drawn walkways and never crosses a room", () => {
    for (const approach of PLAN.approaches) {
      const route = findRoute(PLAN, PLAN.startNodeId, approach.nodeId, all);
      expect(route, approach.placeId).not.toBeNull();
      for (const point of samples(route!)) {
        const onWalkway = PLAN.walkways.some((w) => inside(point, w));
        expect(onWalkway, `${approach.placeId} at ${point.x},${point.y}`).toBe(true);
        for (const place of PLAN.places) {
          const crosses = strictlyInside(point, place.outline);
          expect(crosses, `${approach.placeId} crosses ${place.id}`).toBe(false);
        }
      }
    }
  });
});

// ------------------------------------------------------------------ navigation plan
describe("planNavigation", () => {
  const options = { stepFree: false, reviewMode: false };

  it("today: highlights SHA 356 but draws NO arrows (route unverified)", () => {
    const plan = planNavigation(PLAN, loc("SHA 356"), options);
    expect(plan.highlight?.id).toBe("SHA 356");
    expect(plan.route).toBeNull();
    expect(plan.routeStatus).toBe("unverified");
    expect(plan.message).toBe(DIRECTIONS_PENDING);
  });

  it("after on-site verification: highlight AND orange route to SHA 356", () => {
    const plan = planNavigation(verifiedPlan(), loc("SHA 356"), options);
    expect(plan.routeStatus).toBe("verified");
    expect(plan.route?.nodeIds.at(-1)).toBe("corridor-1003");
    expect(plan.message).toContain("Follow the orange arrows");
  });

  it("Test Centre resolves to SHA 344 with its printed entrance as the approach", () => {
    const plan = planNavigation(verifiedPlan(), loc("Test Center"), options);
    expect(plan.highlight?.id).toBe("SHA 344");
    expect(plan.route?.nodeIds.at(-1)).toBe("east-entrance");
  });

  it.each([null, loc("U Class"), loc("SAS", "Room 345")])(
    "%o: no highlight, no route, staff message",
    (location) => {
      expect(planNavigation(PLAN, location, options)).toEqual({
        highlight: null,
        route: null,
        routeStatus: "none",
        message: SEE_STAFF,
      });
    },
  );

  it("a room with no drawn walkway beside it is highlighted without a route", () => {
    const plan = planNavigation(verifiedPlan(), loc("SHA 352"), options);
    expect(plan.highlight?.id).toBe("SHA 352");
    expect(plan.route).toBeNull();
    expect(plan.message).toBe(DIRECTIONS_PENDING);
  });

  it("step-free: only when every edge is confirmed step-free", () => {
    const stepFree = { ...options, stepFree: true };
    const unconfirmed = planNavigation(verifiedPlan("unverified"), loc("SHA 356"), stepFree);
    expect(unconfirmed.route).toBeNull();
    expect(unconfirmed.routeStatus).toBe("step-free-unverified");
    expect(unconfirmed.message).toBe(STEP_FREE_PENDING);

    const confirmed = planNavigation(verifiedPlan(true), loc("SHA 356"), stepFree);
    expect(confirmed.routeStatus).toBe("verified");
  });

  it("review mode draws a clearly marked draft route for staff only", () => {
    const plan = planNavigation(PLAN, loc("SHA 356"), { ...options, reviewMode: true });
    expect(plan.routeStatus).toBe("review");
    expect(plan.route).not.toBeNull();
    expect(plan.message).toMatch(/STAFF REVIEW MODE.*UNVERIFIED/);
  });

  it("review mode never invents a route to an unresolved location", () => {
    const plan = planNavigation(PLAN, loc("U Class"), { ...options, reviewMode: true });
    expect(plan.route).toBeNull();
    expect(plan.highlight).toBeNull();
  });
});
