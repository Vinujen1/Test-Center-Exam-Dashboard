/**
 * One exam -> what the map should show. Pure function: the UI only renders the result.
 *
 *   location --resolveDestination--> place?
 *            --approach + findRoute--> route?
 *            --> { highlight, route, routeStatus, message }
 *
 * Safety rules enforced here (and tested):
 *   - no place  -> no highlight, no route, staff message
 *   - route only if the START (laptop at the "here" marker), EVERY edge and the
 *     destination approach (entrance / arrival point) are verified
 *     (review mode may draw unverified routes, clearly marked, for staff only)
 *   - step-free route only if every edge is confirmed step-free
 */

import type { ExamLocation } from "../api";
import { SEE_STAFF } from "../copy";
import { resolveDestination } from "./resolve";
import { findRoute, type Route } from "./route";
import type { FloorPlan, Place } from "./types";

export type RouteStatus =
  | "verified" // orange arrows: real directions
  | "review" // dashed draft for staff review mode only
  | "unverified" // a path exists on the drawing but is not confirmed: no arrows
  | "step-free-unverified" // student asked for step-free; not confirmed
  | "none"; // no place, or no walkway beside it

export type NavigationPlan = {
  highlight: Place | null;
  route: Route | null;
  routeStatus: RouteStatus;
  message: string;
};

export type NavigationOptions = {
  stepFree: boolean;
  reviewMode: boolean; // NEXT_PUBLIC_MAP_REVIEW_MODE; never on for students
};

// Shown when the room is highlighted but no verified walking route exists (manager
// wording, 2026-11-24). Missing/unknown rooms still get SEE_STAFF.
export const DIRECTIONS_PENDING = "Room highlighted. Ask Test Centre staff for walking directions.";
/** Shown with a verified route (student-friendly wording, 2026-11-24). */
export const FOLLOW_ARROWS = "Follow the orange arrows to your exam location.";
/** Same, for an area such as the SAS Hallway (it is not a room). */
export const areaDirectionsPending = (place: Place) =>
  `${place.name} highlighted. Ask Test Centre staff for walking directions.`;
export const STEP_FREE_PENDING =
  "A step-free route to this room has not been verified. " + SEE_STAFF;

export function planNavigation(
  plan: FloorPlan,
  location: ExamLocation | null,
  options: NavigationOptions,
): NavigationPlan {
  const resolution = resolveDestination(plan, location);
  if (resolution.kind !== "resolved") {
    return { highlight: null, route: null, routeStatus: "none", message: SEE_STAFF };
  }

  const place = resolution.place;
  const pending = place.kind === "area" ? areaDirectionsPending(place) : DIRECTIONS_PENDING;
  const approach = plan.approaches.find((a) => a.placeId === place.id);
  const follow = FOLLOW_ARROWS;
  if (!approach) {
    return { highlight: place, route: null, routeStatus: "none", message: pending };
  }

  const strict = { verifiedOnly: true, stepFreeOnly: options.stepFree };
  const verified =
    plan.startVerified && approach.verified
      ? findRoute(plan, plan.startNodeId, approach.nodeId, strict)
      : null;
  if (verified) {
    return { highlight: place, route: verified, routeStatus: "verified", message: follow };
  }

  const pendingMessage = options.stepFree ? STEP_FREE_PENDING : pending;
  const pendingStatus: RouteStatus = options.stepFree ? "step-free-unverified" : "unverified";

  if (options.reviewMode) {
    const draft = findRoute(plan, plan.startNodeId, approach.nodeId, {
      verifiedOnly: false,
      stepFreeOnly: false,
    });
    if (draft) {
      return {
        highlight: place,
        route: draft,
        routeStatus: "review",
        message: "STAFF REVIEW MODE: dashed route is UNVERIFIED and must be checked on site.",
      };
    }
  }
  return { highlight: place, route: null, routeStatus: pendingStatus, message: pendingMessage };
}
