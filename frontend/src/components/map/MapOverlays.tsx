/**
 * SVG overlay pieces. Every coordinate is an IMAGE pixel of the floor map; they are
 * rendered inside FloorMap's <svg viewBox="0 0 W H">, which scales them together
 * with the picture. No component here knows the screen size.
 */

import type { Route } from "@/lib/map/route";
import type { Place, Point } from "@/lib/map/types";

const ORANGE = "var(--color-otu-orange)";
const NAVY = "var(--color-otu-navy)";
const REVIEW_GREY = "#5b6676";
const MIN_ARROW_SEGMENT = 70; // px: shorter segments get no mid-arrow (avoids clutter)

/**
 * Orange outline and translucent fill over the destination's drawn outline.
 * Rooms: solid outline. Areas (e.g. the SAS Hallway): dashed outline and a lighter fill,
 * so they read as a region to walk to, not a room, and printed labels stay readable.
 */
export function RoomHighlight({ place }: { place: Place }) {
  const { x, y, width, height } = place.outline;
  const area = place.kind === "area";
  return (
    <g data-testid="room-highlight" data-place={place.id} data-kind={place.kind}>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        fill={ORANGE}
        fillOpacity={area ? 0.16 : 0.22}
        stroke={ORANGE}
        strokeWidth={area ? 7 : 9}
        strokeDasharray={area ? "22 12" : undefined}
        strokeLinejoin="round"
        rx={4}
      />
    </g>
  );
}

const DESTINATION_TEXT = "YOUR ROOM";
const CHAR_WIDTH_EM = 0.72; // generous width of a bold capital, so the text never overflows
/** Below this (image px, ~11 px on a 1366-wide screen) the tag would be unreadable: omit it. */
export const MIN_TAG_FONT = 20;

/**
 * Where the "YOUR ROOM" tag goes: centred INSIDE the room, along its top edge, so it never
 * covers a neighbouring room. Sized from the room's own outline (no per-room data):
 * at most ~20% of the room height (printed room names sit in the middle) and narrow
 * enough to fit the room's width.
 */
export function destinationTag(outline: Place["outline"]) {
  const padX = 0.6; // em
  const fontSize = Math.min(
    30,
    outline.height * 0.2,
    (outline.width - 16) / (DESTINATION_TEXT.length * CHAR_WIDTH_EM + 2 * padX),
  );
  const width = fontSize * (DESTINATION_TEXT.length * CHAR_WIDTH_EM + 2 * padX);
  const height = fontSize * 1.5;
  return {
    fontSize,
    x: outline.x + (outline.width - width) / 2,
    y: outline.y + 7,
    width,
    height,
  };
}

/** High-contrast label (white on navy, ~13:1) that names the highlighted room as theirs. */
export function DestinationLabel({ place }: { place: Place }) {
  if (place.kind === "area") return null; // an area is not "your room"; the left panel names it
  const tag = destinationTag(place.outline);
  if (tag.fontSize < MIN_TAG_FONT) return null; // e.g. narrow SHA 341: the highlight alone
  return (
    <g data-testid="destination-label">
      <rect
        x={tag.x}
        y={tag.y}
        width={tag.width}
        height={tag.height}
        rx={tag.height / 2}
        fill={NAVY}
        stroke="white"
        strokeWidth={3}
      />
      <text
        x={tag.x + tag.width / 2}
        y={tag.y + tag.height / 2}
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={tag.fontSize}
        fontWeight={800}
        letterSpacing="0.06em"
        fill="white"
      >
        {DESTINATION_TEXT}
      </text>
    </g>
  );
}

const toPath = (points: Point[]) =>
  points.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");

/** The hollow ring drawn around the printed "here" marker (image pixels). */
const START_RING = { dy: -26, r: 38 };
const END_MARKER_R = 13;
/** The last arrowhead stops this far before the end, so the end marker stays visible. */
const END_ARROW_GAP = END_MARKER_R + 16;

/**
 * Arrowheads: one at the middle of each long segment and one just before the end, each
 * rotated to that segment's own direction (so corners never get a wrong arrow).
 */
export function arrowPlacements(points: Point[]): { x: number; y: number; angle: number }[] {
  const out: { x: number; y: number; angle: number }[] = [];
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    const length = Math.hypot(b.x - a.x, b.y - a.y);
    const angle = (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI;
    const last = i === points.length - 1;
    // On the last segment, the end arrow sits END_ARROW_GAP before the end: a middle arrow
    // is added only if it stays a full MIN_ARROW_SEGMENT away from it (no bunching).
    const roomForMiddle = last ? length / 2 - END_ARROW_GAP >= MIN_ARROW_SEGMENT : true;
    if (length >= MIN_ARROW_SEGMENT && roomForMiddle) {
      out.push({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, angle });
    }
    if (last) {
      const back = Math.min(END_ARROW_GAP, length / 2);
      const k = length === 0 ? 0 : back / length;
      out.push({ x: b.x - (b.x - a.x) * k, y: b.y - (b.y - a.y) * k, angle });
    }
  }
  return out;
}

/**
 * Merge straight runs: drop points that lie on the line between their neighbours, so a
 * corridor made of several short graph edges is drawn (and arrowed) as one segment.
 */
export function mergeStraightRuns(points: Point[]): Point[] {
  return points.filter((p, i) => {
    if (i === 0 || i === points.length - 1) return true;
    const a = points[i - 1];
    const b = points[i + 1];
    return (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x) !== 0;
  });
}

/**
 * The drawn line starts where the route LEAVES the ring around the printed "here" marker,
 * so the marker itself is never painted over. Walks along the route until it is
 * `ring.r + 4` from the ring centre, and drops the points inside the ring.
 */
export function trimStart(points: Point[]): Point[] {
  if (points.length < 2) return points;
  const centre = { x: points[0].x, y: points[0].y + START_RING.dy };
  const radius = START_RING.r + 4;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    const outside = Math.hypot(b.x - centre.x, b.y - centre.y) >= radius;
    if (!outside) continue;
    // Find where segment a->b crosses the circle (a is inside, b outside): bisection.
    let lo = 0;
    let hi = 1;
    for (let step = 0; step < 30; step++) {
      const mid = (lo + hi) / 2;
      const p = { x: a.x + (b.x - a.x) * mid, y: a.y + (b.y - a.y) * mid };
      if (Math.hypot(p.x - centre.x, p.y - centre.y) >= radius) hi = mid;
      else lo = mid;
    }
    const exit = { x: a.x + (b.x - a.x) * hi, y: a.y + (b.y - a.y) * hi };
    return [exit, ...points.slice(i)];
  }
  return points; // the whole route is inside the ring (degenerate): draw as is
}

/**
 * Route from the kiosk to the destination.
 *  - "verified": solid orange line with arrows (real directions)
 *  - "review":   dashed grey line labelled UNVERIFIED (staff review mode only)
 */
export function RouteArrows({ route, variant }: { route: Route; variant: "verified" | "review" }) {
  const review = variant === "review";
  const colour = review ? REVIEW_GREY : ORANGE;
  const start = route.points[0]; // the printed "here" marker
  const drawn = mergeStraightRuns(trimStart(route.points));
  const path = toPath(drawn);
  const end = route.points[route.points.length - 1];
  return (
    <g data-testid="route" data-variant={variant}>
      {/* White casing keeps the line readable over any background colour. */}
      <path
        d={path}
        fill="none"
        stroke="white"
        strokeWidth={20}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <path
        d={path}
        fill="none"
        stroke={colour}
        strokeWidth={11}
        strokeLinejoin="round"
        strokeLinecap="round"
        strokeDasharray={review ? "26 16" : undefined}
      />
      {arrowPlacements(drawn).map(({ x, y, angle }, i) => (
        <path
          key={i}
          data-testid="route-arrow"
          d="M -16 -15 L 14 0 L -16 15 z"
          transform={`translate(${x} ${y}) rotate(${angle})`}
          fill={colour}
          stroke="white"
          strokeWidth={3}
          strokeLinejoin="round"
        />
      ))}
      {/* Hollow ring around the printed "here" marker: the official marker stays visible. */}
      <circle
        data-testid="route-start"
        cx={start.x}
        cy={start.y + START_RING.dy}
        r={START_RING.r}
        fill="none"
        stroke={NAVY}
        strokeWidth={6}
      />
      {/* Arrival point: navy dot with a white rim, distinct from the orange "here" pin. */}
      <circle
        data-testid="route-end"
        cx={end.x}
        cy={end.y}
        r={END_MARKER_R}
        fill={NAVY}
        stroke="white"
        strokeWidth={5}
      />
      {/* No text is drawn on the map (it would cover printed room labels): review mode
          is announced in the status line above the map instead. */}
    </g>
  );
}
