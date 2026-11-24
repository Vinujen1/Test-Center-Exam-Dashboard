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

/** Orange outline and translucent fill over the destination room's drawn outline. */
export function RoomHighlight({ place }: { place: Place }) {
  const { x, y, width, height } = place.outline;
  return (
    <g data-testid="room-highlight" data-place={place.id}>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        fill={ORANGE}
        fillOpacity={0.22}
        stroke={ORANGE}
        strokeWidth={9}
        strokeLinejoin="round"
        rx={4}
      />
    </g>
  );
}

const toPath = (points: Point[]) =>
  points.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");

/** Arrowheads: one at the middle of each long segment and one at the end, each
 *  rotated to that segment's own direction (so corners never get a wrong arrow). */
export function arrowPlacements(points: Point[]): { x: number; y: number; angle: number }[] {
  const out: { x: number; y: number; angle: number }[] = [];
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1];
    const b = points[i];
    const angle = (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI;
    if (Math.hypot(b.x - a.x, b.y - a.y) >= MIN_ARROW_SEGMENT) {
      out.push({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, angle });
    }
    if (i === points.length - 1) out.push({ x: b.x, y: b.y, angle });
  }
  return out;
}

/**
 * Route from the kiosk to the destination.
 *  - "verified": solid orange line with arrows (real directions)
 *  - "review":   dashed grey line labelled UNVERIFIED (staff review mode only)
 */
export function RouteArrows({ route, variant }: { route: Route; variant: "verified" | "review" }) {
  const review = variant === "review";
  const colour = review ? REVIEW_GREY : ORANGE;
  const path = toPath(route.points);
  const start = route.points[0];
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
      {arrowPlacements(route.points).map(({ x, y, angle }, i) => (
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
        cy={start.y - 26}
        r={38}
        fill="none"
        stroke={NAVY}
        strokeWidth={6}
      />
      {/* No text is drawn on the map (it would cover printed room labels): review mode
          is announced in the status line above the map instead. */}
    </g>
  );
}
