/** Shared types for floor plans. All coordinates are image pixels of the map. */

export type Rect = { x: number; y: number; width: number; height: number };
export type Point = { x: number; y: number };

export type Place = {
  id: string; // canonical id, e.g. "SHA 356"
  name: string; // what the student is shown, e.g. "SHA 356", "Test Centre", "SAS Hallway"
  /** "official-map": the name is printed on the supplied map, so highlighting is safe. */
  label: "official-map";
  /**
   * "room": an enclosed room; routes end OUTSIDE it, at its entrance, and never cross it.
   * "area": a walkable region (e.g. the SAS Hallway); routes may end inside it.
   */
  kind: "room" | "area";
  outline: Rect;
};

export type Alias = {
  text: string; // spreadsheet wording; compared after normalizeAlias()
  placeId: string;
  /** false = plausible but not confirmed by staff: never used to resolve a location. */
  verified: boolean;
};

export type GraphNode = {
  id: string;
  /** start = the printed "here" marker; corridor = on a drawn walkway;
   *  arrival = where a route to an AREA ends (inside it). Informational. */
  kind?: "start" | "corridor" | "arrival";
} & Point;

export type GraphEdge = {
  from: string;
  to: string;
  /** Walked and confirmed on site by staff. Only verified edges produce arrows. */
  verified: boolean;
  /** Step-free (no stairs, steps or other barriers), as confirmed on site. */
  stepFree: true | false | "unverified";
};

export type Approach = {
  placeId: string;
  nodeId: string; // where the route ends, outside the place
  /** The arrival point is confirmed: true for points on a walkway beside a room or inside
   *  an area (no door needed); for an entrance (Test Centre), only after on-site check. */
  verified: boolean;
};

export type FloorPlan = {
  id: string;
  imageWidth: number;
  imageHeight: number;
  startNodeId: string; // the kiosk's position (the printed "here" marker)
  /**
   * The laptop physically stands at the printed "here" marker (confirmed on site).
   * Until true, NO route is shown to students: every route starts from that marker.
   */
  startVerified: boolean;
  places: Place[];
  aliases: Alias[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  approaches: Approach[];
  walkways: Rect[]; // drawn corridors; routes must stay inside these
};
