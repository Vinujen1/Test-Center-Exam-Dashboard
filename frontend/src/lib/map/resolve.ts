/**
 * Exam location (from the API) -> a place on the floor plan, or an honest "don't know".
 *
 * Order of lookup (first VERIFIED match wins):
 *   1. "<area> <room>"   e.g. "SAS ROOM 345"   (a room reference inside an area)
 *   2. "<area>"          e.g. "SHA 356", "TEST CENTER"
 * An unverified alias is reported as such and NEVER used to resolve. No fuzzy matching,
 * no guessing from digits ("345" is not assumed to be "SHA 345").
 */

import type { ExamLocation } from "../api";
import type { FloorPlan, Place } from "./types";

export type Resolution =
  | { kind: "resolved"; place: Place; matched: string } // safe to highlight
  | { kind: "unverified"; matched: string } // an alias exists but staff have not confirmed it
  | { kind: "unknown" } // not in the alias table at all
  | { kind: "missing" }; // the exam has no location

/**
 * "  sha   356 " -> "SHA 356", "sha356" -> "SHA 356". Letters and digits only; everything
 * else is a space; a space between letters and a following number. Identical to
 * backend/app/schedule/locations.py normalize_alias.
 */
export function normalizeAlias(text: string): string {
  return text
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, " ")
    .replace(/([A-Z])(?=[0-9])/g, "$1 ")
    .replace(/ +/g, " ")
    .trim();
}

export function resolveDestination(plan: FloorPlan, location: ExamLocation | null): Resolution {
  if (location === null) return { kind: "missing" };

  const candidates = [
    location.room ? normalizeAlias(`${location.area} ${location.room}`) : null,
    normalizeAlias(location.area),
  ].filter((c): c is string => c !== null && c !== "");

  let sawUnverified: string | null = null;
  for (const candidate of candidates) {
    const alias = plan.aliases.find((a) => normalizeAlias(a.text) === candidate);
    if (!alias) continue;
    if (!alias.verified) {
      sawUnverified ??= candidate;
      // An unconfirmed specific match must NOT silently fall back to its area: e.g.
      // "SAS Room 345" must not be redirected somewhere else just because "SAS" exists.
      break;
    }
    const place = plan.places.find((p) => p.id === alias.placeId);
    if (place) return { kind: "resolved", place, matched: candidate };
  }
  return sawUnverified ? { kind: "unverified", matched: sawUnverified } : { kind: "unknown" };
}
