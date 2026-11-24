/** Shared types for floor plans. All coordinates are image pixels of the map. */

export type Rect = { x: number; y: number; width: number; height: number };
export type Point = { x: number; y: number };

export type Place = {
  id: string; // canonical id, e.g. "SHA 356"
  name: string; // what the map legend calls it
  /** "official-map": the name is printed on the supplied map, so highlighting is safe. */
  label: "official-map";
  outline: Rect;
};

export type Alias = {
  text: string; // spreadsheet wording; compared after normalizeAlias()
  placeId: string;
  /** false = plausible but not confirmed by staff: never used to resolve a location. */
  verified: boolean;
};

export type GraphNode = { id: string } & Point;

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
  /** The door is where this approach assumes, as confirmed on site. */
  verified: boolean;
};

export type FloorPlan = {
  id: string;
  imageWidth: number;
  imageHeight: number;
  startNodeId: string; // the kiosk's position (the printed "here" marker)
  places: Place[];
  aliases: Alias[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  approaches: Approach[];
  walkways: Rect[]; // drawn corridors; routes must stay inside these
};
