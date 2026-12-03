/**
 * Staff review mode: draws UNVERIFIED draft routes (dashed, labelled) so staff can walk
 * them on site and confirm or correct them. Set at BUILD time only:
 *
 *     NEXT_PUBLIC_MAP_REVIEW_MODE=true npm run build
 *
 * Never enable it for a build students use. Default: off.
 */
export const MAP_REVIEW_MODE = process.env.NEXT_PUBLIC_MAP_REVIEW_MODE === "true";

