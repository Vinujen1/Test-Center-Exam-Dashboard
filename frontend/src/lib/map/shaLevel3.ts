/**
 * SHA Level 3 map data. DATA ONLY: no React, no logic.
 *
 * Coordinate system: pixels of /public/maps/sha-level-3.png (1412 x 1114), origin
 * top-left, x to the right, y downward. The SVG overlay uses the same numbers.
 *
 * Every value here was MEASURED from the official map image (wall and room lines
 * located by pixel scanning, 2026-11-23). Nothing is invented. But a drawing is not
 * the building, so three kinds of trust are tracked separately:
 *
 *   place.label = "official-map"   the room's name is printed on the supplied map
 *                                  -> it may be HIGHLIGHTED
 *   alias.verified                 this spreadsheet wording definitely means this place
 *   edge.verified / approach.verified
 *                                  staff walked it on site and confirmed it
 *                                  -> only then may it be used for ARROWS
 *
 * The map shows no doors, so every approach point and corridor edge starts as
 * verified: false. See docs/map-verification.md for the walk-through checklist.
 * To enable a route after on-site confirmation, flip the relevant `verified` flags.
 */

import type { Alias, FloorPlan, GraphEdge, Place, Rect } from "./types";

// --------------------------------------------------------------------- measurements
// Room boundaries, measured along each room row of the image.
const TOP_ROW_X = [163, 247, 333, 418, 502, 588, 672, 757, 843, 928, 1012, 1098];
const TOP_ROW = ["313", "314", "316", "317", "330", "332", "334", "336", "337", "338", "339"];
const SECOND_ROW_X = [333, 418, 502, 588, 672, 758, 842, 928, 1012, 1098];
const SECOND_ROW = ["315", "318", "331", "333", "349", "348", "347", "346", "345"];
const COLUMN_Y = [336, 389, 444, 498, 553, 609]; // SHA 350-354, x 758-842
const COLUMN = ["350", "351", "352", "353", "354"];
const GREEN_ROW_X = [333, 524, 715, 908, 1099];
const GREEN_ROW = ["362", "360", "358", "356"];
const BOTTOM_ROW_X = [405, 681, 957, 1232];
const BOTTOM_ROW = ["361", "359", "357"];

const ROW_Y = {
  top: [57, 167],
  sasHallway: [167, 245],
  second: [245, 336],
  green: [608, 747],
  corridor: [747, 850],
  bottom: [850, 993],
} as const;

/** Centre lines of the drawn walkways (graph nodes sit on these). */
const SAS_HALLWAY_Y = 206;
const CORRIDOR_Y = 800;
const WEST_WALKWAY_X = 114;
const EAST_WALKWAY_X = 1254; // inside the east walkway (1233-1292), in line with the "here" pin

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
    outline: rect(xs[i], y1, xs[i + 1], y2),
  }));
}

const places: Place[] = [
  ...rowPlaces(TOP_ROW, TOP_ROW_X, ROW_Y.top),
  ...rowPlaces(SECOND_ROW, SECOND_ROW_X, ROW_Y.second),
  ...COLUMN.map(
    (name, i): Place => ({
      id: `SHA ${name}`,
      name: `SHA ${name}`,
      label: "official-map",
      outline: rect(758, COLUMN_Y[i], 842, COLUMN_Y[i + 1]),
    }),
  ),
  {
    id: "SHA 344",
    name: "SHA 344 – Test Centre", // printed as "SHA 344 / Test centre"
    label: "official-map",
    outline: rect(842, 336, 1098, 608),
  },
  { id: "SHA 341", name: "SHA 341", label: "official-map", outline: rect(1098, 336, 1233, 427) },
  ...rowPlaces(GREEN_ROW, GREEN_ROW_X, ROW_Y.green),
  ...rowPlaces(BOTTOM_ROW, BOTTOM_ROW_X, ROW_Y.bottom),
];

// --------------------------------------------------------------------- graph
// Nodes on the centre lines of walkways drawn on the map. x positions match the
// centres of the rooms that face each walkway.
const HALLWAY_XS = [205, 290, 375, 460, 545, 630, 715, 800, 885, 970, 1055];
const CORRIDOR_XS = [1180, 1094, 1003, 819, 811, 619, 543, 428]; // east -> west

const nodes = [
  { id: "kiosk", x: 1254, y: 768 }, // tip of the printed orange "here" marker
  { id: "east-corridor", x: EAST_WALKWAY_X, y: CORRIDOR_Y },
  { id: "east-printer", x: EAST_WALKWAY_X, y: 472 },
  { id: "east-entrance", x: EAST_WALKWAY_X, y: 484 }, // printed "Entrance to test center"
  { id: "east-341", x: EAST_WALKWAY_X, y: 381 },
  ...CORRIDOR_XS.map((x) => ({ id: `corridor-${x}`, x, y: CORRIDOR_Y })),
  { id: "west-corridor", x: WEST_WALKWAY_X, y: CORRIDOR_Y },
  { id: "west-hallway", x: WEST_WALKWAY_X, y: SAS_HALLWAY_Y },
  ...HALLWAY_XS.map((x) => ({ id: `hallway-${x}`, x, y: SAS_HALLWAY_Y })),
];

/** Join consecutive node ids with edges. Everything starts UNVERIFIED (see header). */
function chain(ids: readonly string[]): GraphEdge[] {
  return ids.slice(1).map((to, i) => ({
    from: ids[i],
    to,
    verified: false,
    stepFree: "unverified",
  }));
}

const edges: GraphEdge[] = [
  // The "here" marker stands ON the east walkway, so the walkway runs through it:
  // north to the Test Centre entrance and SHA 341, south to the main corridor.
  // Ordered north -> south by y: SHA 341 (381), printer (472), entrance (484), kiosk (768).
  ...chain(["east-341", "east-printer", "east-entrance", "kiosk", "east-corridor"]),
  ...chain([
    "east-corridor",
    ...CORRIDOR_XS.map((x) => `corridor-${x}`),
    "west-corridor",
    "west-hallway",
    ...HALLWAY_XS.map((x) => `hallway-${x}`),
  ]),
];

// --------------------------------------------------------------------- approaches
// Where a route ends for each place. The map draws no doors, so these are the walkway
// points directly beside each room, all UNVERIFIED until staff confirm the doors.
const approachNode: Record<string, string> = {
  "SHA 362": "corridor-428",
  "SHA 360": "corridor-619",
  "SHA 358": "corridor-811",
  "SHA 356": "corridor-1003",
  "SHA 361": "corridor-543",
  "SHA 359": "corridor-819",
  "SHA 357": "corridor-1094",
  "SHA 344": "east-entrance",
  "SHA 341": "east-341",
};
TOP_ROW.forEach((name, i) => (approachNode[`SHA ${name}`] = `hallway-${HALLWAY_XS[i]}`));
SECOND_ROW.forEach((name, i) => (approachNode[`SHA ${name}`] = `hallway-${HALLWAY_XS[i + 2]}`));
// SHA 350-354: no walkway is drawn beside them, so intentionally NO approach.

// --------------------------------------------------------------------- aliases
// Spreadsheet wording -> place. Compared after normalizeAlias() (upper case, single spaces).
const aliases: Alias[] = [
  ...places.map((p) => ({ text: p.id, placeId: p.id, verified: true })), // printed labels
  { text: "TEST CENTRE", placeId: "SHA 344", verified: true }, // printed "Test centre"
  { text: "TEST CENTER", placeId: "SHA 344", verified: true }, // spreadsheet spelling
  // Plausible but NOT confirmed: SAS exams may be held in SHA 345 off the SAS hallway.
  { text: "SAS ROOM 345", placeId: "SHA 345", verified: false },
];

// --------------------------------------------------------------------- walkways
/** The drawn corridors. Tests check every route segment stays inside these. */
const walkways: Rect[] = [
  rect(65, ROW_Y.corridor[0], 1292, ROW_Y.corridor[1]), // main corridor
  rect(1233, 287, 1292, 993), // east walkway
  rect(65, 57, 163, 993), // west walkway
  rect(65, ROW_Y.sasHallway[0], 1098, ROW_Y.sasHallway[1]), // SAS hallway
];

export const SHA_LEVEL_3_PLAN: FloorPlan = {
  id: "SHA-3",
  imageWidth: 1412,
  imageHeight: 1114,
  startNodeId: "kiosk",
  places,
  aliases,
  nodes,
  edges,
  approaches: Object.entries(approachNode).map(([placeId, nodeId]) => ({
    placeId,
    nodeId,
    verified: false,
  })),
  walkways,
};
