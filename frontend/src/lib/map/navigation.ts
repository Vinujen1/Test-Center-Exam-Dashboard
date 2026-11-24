/**
 * One exam -> what the map should show. Pure function: the UI only renders the result.
 *
 *   location --resolveDestination--> place?
 *            --approach + findRoute--> route?
 *            --> { highlight, route, routeStatus, message }
 *
 * Safety rules enforced here (and tested):
 *   - no place  -> no highlight, no route, staff message
 *   - route only if EVERY edge and the destination approach are verified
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

export const DIRECTIONS_PENDING =
  "Walking directions to this room have not been verified yet. " + SEE_STAFF;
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
  const approach = plan.approaches.find((a) => a.placeId === place.id);
  const follow = `Follow the orange arrows from the “here” marker to ${place.name}.`;
  if (!approach) {
    return { highlight: place, route: null, routeStatus: "none", message: DIRECTIONS_PENDING };
  }

  const strict = { verifiedOnly: true, stepFreeOnly: options.stepFree };
  const verified = approach.verified
    ? findRoute(plan, plan.startNodeId, approach.nodeId, strict)
    : null;
  if (verified) {
    return { highlight: place, route: verified, routeStatus: "verified", message: follow };
  }

  const pendingMessage = options.stepFree ? STEP_FREE_PENDING : DIRECTIONS_PENDING;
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
