import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { SEE_STAFF } from "../copy";
import {
  DIRECTIONS_PENDING,
  FOLLOW_ARROWS,
  STEP_FREE_PENDING,
  areaDirectionsPending,
  planNavigation,
} from "./navigation";
import { normalizeAlias, resolveDestination } from "./resolve";
import { findRoute, type Route } from "./route";
import { SHA_LEVEL_3_PLAN as PLAN } from "./shaLevel3";
import type { FloorPlan, Point, Rect } from "./types";

const loc = (area: string, room: string | null = null) => ({ area, room });

/** A copy of the real plan where staff have confirmed everything (for testing arrows). */
function verifiedPlan(stepFree: boolean | "unverified" = true): FloorPlan {
  return {
    ...PLAN,
    startVerified: true,
    edges: PLAN.edges.map((e) => ({ ...e, verified: true, stepFree })),
    approaches: PLAN.approaches.map((a) => ({ ...a, verified: true })),
    aliases: PLAN.aliases.map((a) => ({ ...a, verified: true })),
  };
}

const inside = (p: Point, r: Rect) =>
  p.x >= r.x && p.x <= r.x + r.width && p.y >= r.y && p.y <= r.y + r.height;
const node = (id: string) => PLAN.nodes.find((n) => n.id === id)!;
const rooms = PLAN.places.filter((p) => p.kind === "room");
/** Compass direction of each segment of a route (axis-aligned graph). */
const directions = (points: Point[]) =>
  points.slice(1).map((b, i) => {
    const a = points[i];
    if (a.x === b.x) return b.y < a.y ? "up" : "down";
    return b.x < a.x ? "left" : "right";
  });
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

  it("enables ONLY what the project owner confirmed (2026-11-24); nothing else", () => {
    expect(PLAN.startVerified).toBe(true); // laptop at the printed "here" marker
    expect(PLAN.approaches.every((a) => a.verified)).toBe(true);
    // The west walkway and the west part of the SAS hallway are used by no confirmed
    // route, so they stay unverified.
    const unverified = PLAN.edges.filter((e) => !e.verified).map((e) => `${e.from}->${e.to}`);
    expect(unverified).toEqual([
      "classroom-428->west-classroom",
      "west-classroom->west-sas",
      "west-sas->sas-205",
      "sas-205->sas-375",
      "sas-375->sas-545",
      "sas-545->sas-715",
      "sas-715->sas-885",
      "sas-885->sas-1055",
    ]);
    expect(PLAN.edges.every((e) => e.stepFree === "unverified")).toBe(true); // never claimed
  });

  it("every confirmed route uses only verified edges", () => {
    const strict = { verifiedOnly: true, stepFreeOnly: false };
    for (const approach of PLAN.approaches) {
      const all = findRoute(PLAN, PLAN.startNodeId, approach.nodeId, { verifiedOnly: false, stepFreeOnly: false })!;
      const verified = findRoute(PLAN, PLAN.startNodeId, approach.nodeId, strict);
      expect(verified?.nodeIds, approach.placeId).toEqual(all.nodeIds); // same geometry as before
    }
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

  it("shared official place names equal the map's names (used to clean spreadsheet rooms)", () => {
    const file = resolve(process.cwd(), "..", "shared", "known-locations.json");
    const shared = JSON.parse(readFileSync(file, "utf-8")) as { places: Record<string, string> };
    expect(shared.places).toEqual(Object.fromEntries(PLAN.places.map((p) => [p.id, p.name])));
  });

  it("shared verifiedRoutes lists exactly the places with a verified route (staff portal)", () => {
    const file = resolve(process.cwd(), "..", "shared", "known-locations.json");
    const shared = JSON.parse(readFileSync(file, "utf-8")) as { verifiedRoutes: string[] };
    const options = { stepFree: false, reviewMode: false };
    const routed = PLAN.places
      .filter((p) => planNavigation(PLAN, { area: p.id, room: null }, options).routeStatus === "verified")
      .map((p) => p.id);
    expect([...shared.verifiedRoutes].sort()).toEqual(routed.sort());
  });

  it("only places LABELLED on the 2026-11-24 map exist; SAS Hallway is an AREA", () => {
    expect(rooms.map((p) => p.id).sort()).toEqual(
      ["SHA 341", "SHA 344", "SHA 356", "SHA 357", "SHA 358", "SHA 359", "SHA 360", "SHA 361", "SHA 362"],
    );
    expect(PLAN.places.filter((p) => p.kind === "area").map((p) => [p.id, p.name])).toEqual([
      ["SAS HALLWAY", "SAS Hallway"],
    ]);
    expect(PLAN.places.find((p) => p.id === "SHA 344")?.name).toBe("Test Centre");
  });

  it("starts at the printed 'here' marker; the route line runs clear of printed text", () => {
    expect(PLAN.startNodeId).toBe("kiosk");
    expect(node("kiosk")).toMatchObject({ kind: "start", x: 1254, y: 768 });
    expect(node("east-entrance")).toMatchObject({ x: 1244, y: 512 }); // level with the printed arrow
    // East-walkway route line +- 10 px casing stays left of the "Entrance to test center"
    // text (x >= 1257) and its arrow (x >= 1268), and inside the walkway (x >= 1234).
    for (const n of PLAN.nodes.filter((n) => n.id.startsWith("east-"))) {
      expect(n.x - 10 >= 1234 && n.x + 10 < 1257, n.id).toBe(true);
    }
  });

  it("every corridor edge is a clean horizontal or vertical line", () => {
    for (const e of PLAN.edges) {
      const a = node(e.from);
      const b = node(e.to);
      expect(a.x === b.x || a.y === b.y, `${e.from}->${e.to}`).toBe(true);
    }
  });

  it("no room outline overlaps a walkway", () => {
    for (const place of rooms) {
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
    expect(normalizeAlias("sha356")).toBe("SHA 356"); // same rule as the backend cleaner
    expect(normalizeAlias("SHA-356")).toBe("SHA 356");
    expect(normalizeAlias("U Class")).toBe("U CLASS");
  });

  it.each([
    [loc("SHA 356"), "SHA 356"],
    [loc("sha  356"), "SHA 356"],
    [loc("SHA 344"), "SHA 344"],
    [loc("Test Center"), "SHA 344"],
    [loc("Test Centre"), "SHA 344"],
    [loc("Test Center", "Room 2"), "SHA 344"], // a room inside the Test Centre: highlight the area
    [loc("SHA 341"), "SHA 341"],
    [loc("SHA 357"), "SHA 357"],
    [loc("SHA 358"), "SHA 358"],
    [loc("SHA 359"), "SHA 359"],
    [loc("SHA 360"), "SHA 360"],
    [loc("SHA 361"), "SHA 361"],
    [loc("SHA 362"), "SHA 362"],
    [loc("SAS"), "SAS HALLWAY"],
    [loc("sas"), "SAS HALLWAY"],
    [loc("SAS Hallway"), "SAS HALLWAY"],
    // A room number inside SAS highlights the hallway AREA, never a guessed room.
    [loc("SAS", "Room 345"), "SAS HALLWAY"],
  ])("%o -> %s", (location, placeId) => {
    const result = resolveDestination(PLAN, location);
    expect(result.kind).toBe("resolved");
    expect(result.kind === "resolved" && result.place.id).toBe(placeId);
  });

  // The real data has no unverified alias today, so the rule is tested on a copy with one.
  const withPendingAlias: FloorPlan = {
    ...PLAN,
    aliases: [...PLAN.aliases, { text: "SAS ROOM 345", placeId: "SHA 356", verified: false }],
  };

  it("an unverified alias is NOT resolved (and never falls back to its area)", () => {
    expect(resolveDestination(withPendingAlias, loc("SAS", "Room 345"))).toEqual({
      kind: "unverified",
      matched: "SAS ROOM 345",
    });
  });

  it("an alias resolves once staff verify it", () => {
    const result = resolveDestination(
      { ...withPendingAlias, aliases: withPendingAlias.aliases.map((a) => ({ ...a, verified: true })) },
      loc("SAS", "Room 345"),
    );
    expect(result.kind === "resolved" && result.place.id).toBe("SHA 356");
  });

  it.each([
    loc("SHA 345"), // an SAS-hallway room: not labelled, never guessed
    loc("SHA 313"), // drawn but no longer labelled on the 2026-11-24 map
    loc("SHA 352"), // the SHA 350-354 column is not on the 2026-11-24 map
    loc("U Class"),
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
  const strict = { verifiedOnly: true, stepFreeOnly: false };

  it("SHA 356: from the marker, down to the classroom hallway, then west to the room", () => {
    const route = findRoute(PLAN, "kiosk", "classroom-1003", all)!;
    expect(route.nodeIds).toEqual([
      "kiosk",
      "east-kiosk",
      "east-hallway",
      "classroom-1180",
      "classroom-1094",
      "classroom-1003",
    ]);
    expect(directions(route.points).slice(1)).toEqual(["down", "left", "left", "left"]);
  });

  it("Test Centre: straight north along the east walkway, never through the printer room", () => {
    const route = findRoute(PLAN, "kiosk", "east-entrance", all)!;
    expect(route.nodeIds).toEqual(["kiosk", "east-kiosk", "east-entrance"]);
    expect(directions(route.points).slice(1)).toEqual(["up"]);
    const printer = { x: 1099, y: 427, width: 134, height: 92 }; // printed "Printer room"
    for (const p of samples(route)) expect(strictlyInside(p, printer)).toBe(false);
  });

  it("SAS Hallway: up the right-side walkway, then left (through the gap) into the hallway", () => {
    const route = findRoute(PLAN, "kiosk", "sas-1055", all)!;
    expect(route.nodeIds).toEqual([
      "kiosk",
      "east-kiosk",
      "east-entrance",
      "east-printer",
      "east-341",
      "east-north",
      "gap-west",
      "sas-connector",
      "sas-1055",
    ]);
    // Collapse repeated directions: up the walkway, left, up through the connector, left.
    const steps = directions(route.points).slice(1);
    const turns = steps.filter((d, i) => d !== steps[i - 1]);
    expect(turns).toEqual(["up", "left", "up", "left"]);
    expect(route.points.at(-1)).toEqual({ x: 1055, y: 206 }); // arrival point in the hallway
  });

  it("returns null when only unverified edges exist and verification is required", () => {
    expect(findRoute(PLAN, "kiosk", "west-sas", strict)).toBeNull(); // unconfirmed west walkway
  });

  it("excludes unverified segments: an unconfirmed connector forces another verified way, or none", () => {
    const connector = (e: { from: string; to: string }) => [e.from, e.to].includes("sas-connector");
    const noConnector: FloorPlan = {
      ...verifiedPlan(),
      edges: verifiedPlan().edges.map((e) => (connector(e) ? { ...e, verified: false } : e)),
    };
    const around = findRoute(noConnector, "kiosk", "sas-1055", strict)!;
    expect(around.nodeIds).not.toContain("sas-connector");
    expect(around.nodeIds).toContain("west-sas"); // the long, fully verified way round

    const westAlsoUnverified: FloorPlan = {
      ...noConnector,
      edges: noConnector.edges.map((e) => (e.from === "west-classroom" ? { ...e, verified: false } : e)),
    };
    expect(findRoute(westAlsoUnverified, "kiosk", "sas-1055", strict)).toBeNull();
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

  it("every route starts at the marker, stays on drawn walkways and never crosses a room", () => {
    for (const approach of PLAN.approaches) {
      const route = findRoute(PLAN, PLAN.startNodeId, approach.nodeId, all);
      expect(route, approach.placeId).not.toBeNull();
      expect(route!.nodeIds[0]).toBe("kiosk");
      for (const point of samples(route!)) {
        const onWalkway = PLAN.walkways.some((w) => inside(point, w));
        expect(onWalkway, `${approach.placeId} at ${point.x},${point.y}`).toBe(true);
        for (const room of rooms) {
          const crosses = strictlyInside(point, room.outline);
          expect(crosses, `${approach.placeId} crosses ${room.id}`).toBe(false);
        }
      }
    }
  });

  it("room routes end OUTSIDE the room at its entrance; area routes end INSIDE the area", () => {
    for (const approach of PLAN.approaches) {
      const place = PLAN.places.find((p) => p.id === approach.placeId)!;
      const end = node(approach.nodeId);
      expect(inside(end, place.outline), place.id).toBe(place.kind === "area");
    }
  });
});

// ------------------------------------------------------------------ navigation plan
describe("planNavigation", () => {
  const options = { stepFree: false, reviewMode: false };

  it("SHA 356: highlight AND verified orange route, student-friendly message", () => {
    const plan = planNavigation(PLAN, loc("SHA 356"), options);
    expect(plan.highlight?.id).toBe("SHA 356");
    expect(plan.routeStatus).toBe("verified");
    expect(plan.route?.nodeIds.at(-1)).toBe("classroom-1003");
    expect(plan.message).toBe("Follow the orange arrows to your exam location.");
  });

  it("after on-site verification: highlight AND orange route to SHA 356", () => {
    const plan = planNavigation(verifiedPlan(), loc("SHA 356"), options);
    expect(plan.routeStatus).toBe("verified");
    expect(plan.route?.nodeIds[0]).toBe("kiosk");
    expect(plan.route?.nodeIds.at(-1)).toBe("classroom-1003");
    expect(plan.message).toContain("Follow the orange arrows");
  });

  it("no route while the laptop position is unconfirmed, even if every edge is verified", () => {
    const plan = planNavigation({ ...verifiedPlan(), startVerified: false }, loc("SHA 356"), options);
    expect(plan.highlight?.id).toBe("SHA 356");
    expect(plan.route).toBeNull();
    expect(plan.message).toBe(DIRECTIONS_PENDING);
  });

  it.each([
    ["SHA 356", "classroom-1003"],
    ["SHA 358", "classroom-811"],
    ["SHA 360", "classroom-619"],
    ["SHA 362", "classroom-428"],
    ["SHA 357", "classroom-1094"],
    ["SHA 359", "classroom-819"],
    ["SHA 361", "classroom-543"],
    ["SHA 341", "east-341"],
    ["Test Center", "east-entrance"],
    ["Test Centre", "east-entrance"],
    ["SHA 344", "east-entrance"],
    ["SAS", "sas-1055"],
    ["SAS Hallway", "sas-1055"],
  ])("operational: %s gets a verified route from 'here' to %s", (area, end) => {
    const plan = planNavigation(PLAN, loc(area), options);
    expect(plan.routeStatus).toBe("verified");
    expect(plan.route?.nodeIds[0]).toBe("kiosk");
    expect(plan.route?.nodeIds.at(-1)).toBe(end);
    expect(plan.message).toBe(FOLLOW_ARROWS);
  });

  it("an unverified entrance prevents directions even when every corridor is verified", () => {
    const doorUnconfirmed: FloorPlan = {
      ...verifiedPlan(),
      approaches: verifiedPlan().approaches.map((a) =>
        a.placeId === "SHA 344" ? { ...a, verified: false } : a,
      ),
    };
    const plan = planNavigation(doorUnconfirmed, loc("Test Centre"), options);
    expect(plan.highlight?.id).toBe("SHA 344");
    expect(plan.route).toBeNull();
    expect(plan.message).toBe(DIRECTIONS_PENDING);
  });

  it("SAS: highlights the SAS Hallway AREA and routes up then left (via east-north)", () => {
    const plan = planNavigation(PLAN, loc("SAS"), options);
    expect(plan.highlight).toMatchObject({ id: "SAS HALLWAY", kind: "area", name: "SAS Hallway" });
    expect(plan.route?.nodeIds).toContain("east-north");
    expect(plan.route?.nodeIds).not.toContain("west-sas");
  });

  it("an area with no verified route still gets area wording (safeguard kept)", () => {
    const unconfirmed: FloorPlan = { ...PLAN, startVerified: false };
    const plan = planNavigation(unconfirmed, loc("SAS"), options);
    expect(plan.route).toBeNull();
    expect(plan.message).toBe(areaDirectionsPending(plan.highlight!));
  });

  it("SAS after verification: route up and left to the hallway arrival point", () => {
    const plan = planNavigation(verifiedPlan(), loc("SAS"), options);
    expect(plan.routeStatus).toBe("verified");
    expect(plan.route?.nodeIds).toContain("east-north");
    expect(plan.route?.nodeIds.at(-1)).toBe("sas-1055");
    expect(plan.message).toBe(FOLLOW_ARROWS);
  });

  it("Test Centre resolves to SHA 344 with its printed entrance as the approach", () => {
    const plan = planNavigation(verifiedPlan(), loc("Test Center"), options);
    expect(plan.highlight?.id).toBe("SHA 344");
    expect(plan.route?.nodeIds.at(-1)).toBe("east-entrance");
  });

  it.each([null, loc("U Class"), loc("U Class", "Room 12"), loc("SHA 345")])(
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

  it("a room with no approach point is highlighted without a route", () => {
    const noApproach = {
      ...verifiedPlan(),
      approaches: verifiedPlan().approaches.filter((a) => a.placeId !== "SHA 356"),
    };
    const plan = planNavigation(noApproach, loc("SHA 356"), options);
    expect(plan.highlight?.id).toBe("SHA 356");
    expect(plan.route).toBeNull();
    expect(plan.message).toBe(DIRECTIONS_PENDING);
  });

  it("engine safeguard kept: step-free only when every edge is confirmed step-free", () => {
    const stepFree = { ...options, stepFree: true };
    const unconfirmed = planNavigation(verifiedPlan("unverified"), loc("SHA 356"), stepFree);
    expect(unconfirmed.route).toBeNull();
    expect(unconfirmed.routeStatus).toBe("step-free-unverified");
    expect(unconfirmed.message).toBe(STEP_FREE_PENDING);

    const confirmed = planNavigation(verifiedPlan(true), loc("SHA 356"), stepFree);
    expect(confirmed.routeStatus).toBe("verified");
  });

  it("review mode draws a clearly marked draft route for staff only", () => {
    const unconfirmed: FloorPlan = { ...PLAN, startVerified: false };
    const plan = planNavigation(unconfirmed, loc("SHA 356"), { ...options, reviewMode: true });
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
