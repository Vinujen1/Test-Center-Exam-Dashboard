/**
 * SHA Level 3 map data. DATA ONLY: no React, no logic.
 *
 * Coordinate system: pixels of /public/maps/sha-level-3-v2.png (1412 x 1114), origin
 * top-left, x to the right, y downward. The SVG overlay uses the same numbers.
 *
 * Image: the updated map supplied 2026-11-24 ("Shaw 3rd Floor Map.png"). Every value
 * here was RE-MEASURED from that image (wall and room lines located by pixel scanning,
 * 2026-11-24; all within 2 px of the 2026-11-23 measurements of the previous map).
 * Nothing is invented. A drawing is not the building, so three kinds of trust are
 * tracked separately:
 *
 *   place.label = "official-map"   the room's name is printed on the supplied map
 *                                  -> it may be HIGHLIGHTED
 *   alias.verified                 this spreadsheet wording definitely means this place
 *   edge.verified / approach.verified
 *                                  staff walked it on site and confirmed it
 *                                  -> only then may it be used for ARROWS
 *
 * Changes from the previous map image:
 *   - The rooms along the SAS hallway are drawn but NO LONGER LABELLED, and the
 *     SHA 350-354 column is no longer drawn. Unlabelled cells cannot be identified,
 *     so they are not places: those room numbers now resolve to "unknown" (staff
 *     message) instead of a guessed highlight.
 *   - The Test Centre is printed as "Test Center" (the "SHA 344" label was removed).
 *   - "CORRIDOR" is now printed as "CLASSROOM HALLWAY".
 *
 * A student sees orange arrows only when the start, EVERY edge on the route and the
 * destination's arrival point are all verified. See docs/map-verification.md.
 *
 * CONFIRMED by the project owner, 2026-11-24: the laptop stands at the printed "here"
 * marker, and the routes to the SHA classrooms, the Test Centre (entrance beside the
 * printed arrow) and the SAS Hallway (up the right-side walkway, left through the gap and
 * the pale-blue block). Only the edges those routes use are verified; the west walkway and
 * the west part of the SAS hallway are NOT (no confirmed route uses them).
 */

import type { Alias, FloorPlan, GraphEdge, GraphNode, Place, Rect } from "./types";

// --------------------------------------------------------------------- measurements
// Labelled room rows (boundaries measured along each row of the image).
const GREEN_ROW_X = [333, 524, 715, 908, 1099];
const GREEN_ROW = ["362", "360", "358", "356"];
const BOTTOM_ROW_X = [405, 681, 957, 1232];
const BOTTOM_ROW = ["361", "359", "357"];

const ROW_Y = {
  sasHallway: [167, 245],
  green: [608, 747],
  classroomHallway: [747, 850], // printed "CLASSROOM HALLWAY"
  bottom: [850, 993],
} as const;

/** Centre lines of the drawn walkways (graph nodes sit on these). */
const SAS_HALLWAY_Y = 206;
const CLASSROOM_HALLWAY_Y = 800;
const WEST_WALKWAY_X = 114;
/**
 * Route line in the east walkway (inner edges x 1234-1293). x = 1244 keeps the line and
 * its white casing (1234-1254) clear of the printed "Entrance to test center" text
 * (starts x 1257), its arrow (x 1268) and most of the "here" pin (x 1238-1275).
 */
const EAST_ROUTE_X = 1244;
/** The white gap between the pale-blue block (bottom y 290) and SHA 341 (top y 336). */
const NORTH_GAP_Y = 313;
/** Centre of the pale-blue block (x 1100-1233) that joins the gap to the SAS hallway. */
const CONNECTOR_X = 1166;

const rect = (x1: number, y1: number, x2: number, y2: number): Rect => ({
  x: x1,
  y: y1,
  width: x2 - x1,
  height: y2 - y1,
});

function rowPlaces(
  names: readonly string[],
  xs: readonly number[],
  [y1, y2]: readonly [number, number],
): Place[] {
  return names.map((name, i) => ({
    id: `SHA ${name}`,
    name: `SHA ${name}`,
    label: "official-map",
    kind: "room",
    outline: rect(xs[i], y1, xs[i + 1], y2),
  }));
}

const places: Place[] = [
  {
    // Internal id kept as "SHA 344" (its room number on the previous official map) so
    // staff reports and verified aliases stay stable. The new map prints "Test Center".
    id: "SHA 344",
    name: "Test Centre",
    label: "official-map",
    kind: "room",
    outline: rect(843, 336, 1099, 608),
  },
  {
    id: "SHA 341",
    name: "SHA 341",
    label: "official-map",
    kind: "room",
    outline: rect(1099, 336, 1233, 427),
  },
  {
    // The hallway band printed "SAS HALLWAY" between the two rows of SAS rooms. An AREA:
    // individual SAS rooms are not labelled on this map and are never guessed.
    id: "SAS HALLWAY",
    name: "SAS Hallway",
    label: "official-map",
    kind: "area",
    outline: rect(163, ROW_Y.sasHallway[0], 1098, ROW_Y.sasHallway[1]),
  },
  ...rowPlaces(GREEN_ROW, GREEN_ROW_X, ROW_Y.green),
  ...rowPlaces(BOTTOM_ROW, BOTTOM_ROW_X, ROW_Y.bottom),
];

// --------------------------------------------------------------------- graph
// Nodes on the centre lines of walkways drawn on the map. Classroom-hallway x positions
// are the centres of the rooms that face it; SAS-hallway nodes are spaced along the
// drawn hallway (no destinations there now; kept so the routing graph still covers
// every drawn walkway for future use).
const HALLWAY_XS = [205, 375, 545, 715, 885, 1055];
const CLASSROOM_HALLWAY_XS = [1180, 1094, 1003, 819, 811, 619, 543, 428]; // east -> west

const nodes: GraphNode[] = [
  { id: "kiosk", kind: "start", x: 1254, y: 768 }, // tip of the printed orange "here" marker
  { id: "east-kiosk", kind: "corridor", x: EAST_ROUTE_X, y: 768 }, // beside the marker
  { id: "east-hallway", kind: "corridor", x: EAST_ROUTE_X, y: CLASSROOM_HALLWAY_Y },
  { id: "east-entrance", kind: "corridor", x: EAST_ROUTE_X, y: 512 }, // level with the printed entrance arrow
  { id: "east-printer", kind: "corridor", x: EAST_ROUTE_X, y: 472 }, // beside the printed "Printer room"
  { id: "east-341", kind: "corridor", x: EAST_ROUTE_X, y: 381 },
  { id: "east-north", kind: "corridor", x: EAST_ROUTE_X, y: NORTH_GAP_Y }, // top of the east walkway
  { id: "gap-west", kind: "corridor", x: CONNECTOR_X, y: NORTH_GAP_Y }, // in the white gap
  { id: "sas-connector", kind: "corridor", x: CONNECTOR_X, y: SAS_HALLWAY_Y }, // pale-blue block
  ...CLASSROOM_HALLWAY_XS.map((x) => ({
    id: `classroom-${x}`,
    kind: "corridor" as const,
    x,
    y: CLASSROOM_HALLWAY_Y,
  })),
  { id: "west-classroom", kind: "corridor", x: WEST_WALKWAY_X, y: CLASSROOM_HALLWAY_Y },
  { id: "west-sas", kind: "corridor", x: WEST_WALKWAY_X, y: SAS_HALLWAY_Y },
  ...HALLWAY_XS.map((x) => ({
    id: `sas-${x}`,
    // sas-1055: the SAS Hallway arrival point, just inside its east end.
    kind: x === 1055 ? ("arrival" as const) : ("corridor" as const),
    x,
    y: SAS_HALLWAY_Y,
  })),
];

/** Join consecutive node ids with edges. `verified` = confirmed (see header). */
function chain(ids: readonly string[], verified: boolean): GraphEdge[] {
  return ids.slice(1).map((to, i) => ({
    from: ids[i],
    to,
    verified,
    stepFree: "unverified", // never claimed: no step-free route is offered
  }));
}

const CONFIRMED = true; // project owner, 2026-11-24
const UNCONFIRMED = false;

const edges: GraphEdge[] = [
  // The "here" marker stands ON the east walkway. The route line runs just west of it.
  { from: "kiosk", to: "east-kiosk", verified: CONFIRMED, stepFree: "unverified" },
  // East walkway, north -> south by y: top (313), SHA 341 (381), printer (472),
  // entrance (512), beside the kiosk (768), classroom hallway (800).
  ...chain(
    ["east-north", "east-341", "east-printer", "east-entrance", "east-kiosk", "east-hallway"],
    CONFIRMED,
  ),
  // To the SAS hallway, "up then left" (project owner, 2026-11-24): from the top of the
  // east walkway, west through the white gap, north through the pale-blue block, west
  // into the hallway. The map draws no wall along this path, but it does NOT label the
  // pale-blue block as a walkway; the project owner confirmed it is open floor.
  ...chain(["east-north", "gap-west", "sas-connector", "sas-1055"], CONFIRMED),
  // Classroom hallway, east -> west, past every classroom (to SHA 362 at classroom-428).
  ...chain(["east-hallway", ...CLASSROOM_HALLWAY_XS.map((x) => `classroom-${x}`)], CONFIRMED),
  // Beyond SHA 362: up the west walkway and east along the SAS hallway. Used by no
  // confirmed route, so kept for the graph but UNCONFIRMED.
  ...chain(
    ["classroom-428", "west-classroom", "west-sas", ...HALLWAY_XS.map((x) => `sas-${x}`)],
    UNCONFIRMED,
  ),
];

// --------------------------------------------------------------------- approaches
// Where a route ends for each place (final scope, 2026-11-24: no door-to-door navigation).
//   SHA classrooms: the walkway point beside the room. No door is needed, so the arrival
//                   point itself needs no confirmation; the route still needs the start
//                   and every walkway edge confirmed.
//   SAS Hallway:    a point inside the hallway (an area); same rule.
//   Test Centre:    its ENTRANCE, which must be confirmed on site (only gated arrival).
const approachNode: Record<string, string> = {
  "SHA 362": "classroom-428",
  "SHA 360": "classroom-619",
  "SHA 358": "classroom-811",
  "SHA 356": "classroom-1003",
  "SHA 361": "classroom-543",
  "SHA 359": "classroom-819",
  "SHA 357": "classroom-1094",
  "SHA 344": "east-entrance", // beside the printed entrance arrow; actual door unconfirmed
  "SHA 341": "east-341",
  "SAS HALLWAY": "sas-1055", // arrival point inside the hallway's east end
};

/** Destinations whose arrival point is a real entrance that staff must confirm. */
const ENTRANCE_REQUIRED = new Set(["SHA 344"]); // Test Centre
/** Entrances confirmed on site (project owner, 2026-11-24). */
const ENTRANCE_CONFIRMED = new Set(["SHA 344"]);

// --------------------------------------------------------------------- aliases
// Spreadsheet wording -> place. Compared after normalizeAlias() (upper case, single spaces).
const aliases: Alias[] = [
  ...places.map((p) => ({ text: p.id, placeId: p.id, verified: true })),
  // Printed on the new map as "Test Center"; "Centre" is the university spelling.
  { text: "TEST CENTER", placeId: "SHA 344", verified: true },
  { text: "TEST CENTRE", placeId: "SHA 344", verified: true },
  // "SAS" in the spreadsheet = the SAS Hallway AREA (project owner, 2026-11-24). "SAS
  // HALLWAY" is generated above from the place id. Never an individual SAS/SHA room.
  { text: "SAS", placeId: "SAS HALLWAY", verified: true },
  // "SHA 344" (generated above) stays verified: the previous official map printed
  // "SHA 344 / Test centre" in this same outline. Staff reconfirmation is requested in
  // docs/map-verification.md because the new map no longer prints the number.
  //
  // Deliberately NO alias for "SAS Room 345" (or any SAS room number) or "U Class": the
  // map labels no SAS room, and an SAS room number is never assumed to be an SHA room.
  // ("SAS" + "Room 345" therefore resolves to the SAS Hallway area via "SAS".)
];

// --------------------------------------------------------------------- walkways
/** The drawn corridors. Tests check every route segment stays inside these. */
const walkways: Rect[] = [
  rect(65, ROW_Y.classroomHallway[0], 1292, ROW_Y.classroomHallway[1]), // classroom hallway
  rect(1233, 287, 1292, 993), // east walkway
  rect(65, 57, 163, 993), // west walkway
  rect(65, ROW_Y.sasHallway[0], 1098, ROW_Y.sasHallway[1]), // SAS hallway
  rect(1098, 290, 1292, 336), // white gap: top of the east walkway -> pale-blue block
  rect(1098, 57, 1233, 290), // pale-blue block joining the gap to the SAS hallway (unverified)
];

export const SHA_LEVEL_3_PLAN: FloorPlan = {
  id: "SHA-3",
  imageWidth: 1412,
  imageHeight: 1114,
  startNodeId: "kiosk",
  startVerified: true, // laptop at the printed "here" marker: project owner, 2026-11-24
  places,
  aliases,
  nodes,
  edges,
  approaches: Object.entries(approachNode).map(([placeId, nodeId]) => ({
    placeId,
    nodeId,
    // Walkway arrival points need no door; the Test Centre entrance was confirmed too.
    verified: !ENTRANCE_REQUIRED.has(placeId) || ENTRANCE_CONFIRMED.has(placeId),
  })),
  walkways,
};
