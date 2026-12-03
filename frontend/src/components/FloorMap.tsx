"use client";

import type { ReactNode } from "react";

import { MAX_SCALE, MIN_SCALE, useMapView } from "@/hooks/useMapView";

type Rect = { x: number; y: number; width: number; height: number };

export type MapDefinition = {
  src: string;
  width: number; // natural pixel size of the image = the overlay coordinate system
  height: number;
  /**
   * The part of the image that is shown: the whole drawing plus a small margin, with the
   * image's empty page border trimmed (no room, corridor or label is ever cut). Image
   * pixel coordinates, so the overlay geometry is unaffected.
   */
  view: Rect;
  label: string;
  alt: string;
};

/**
 * The SHA Level 3 map supplied by the Test Centre (updated 2026-11-24).
 * The file name is versioned so a kiosk browser can never show a cached older map.
 * width/height MUST equal the image's pixel size: they define the overlay coordinates.
 * view: the drawing's ink spans x 64-1349, y 57-1071 (measured 2026-11-24); 20 px margin.
 */
export const SHA_LEVEL_3: MapDefinition = {
  src: "/maps/sha-level-3-v2.png",
  width: 1412,
  height: 1114,
  view: { x: 44, y: 37, width: 1325, height: 1054 },
  label: "SHA – Level 03",
  alt:
    "Floor map of the Shaw building, level 3: the SAS hallway, the classroom hallway with " +
    "rooms SHA 356 to SHA 362, the Test Centre and its entrance, SHA 341, the printer room, " +
    "stairs, washrooms and the lift. The 'here' marker shows this kiosk.",
};

const CONTROL =
  "flex h-10 min-w-10 items-center justify-center rounded-lg border-2 border-otu-line bg-white px-2.5 text-xl font-bold leading-none text-otu-navy " +
  "hover:border-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 disabled:opacity-40 disabled:hover:border-otu-line";

/**
 * Full floor map with zoom/pan, drawn as ONE <svg> in the image's own pixel space.
 *
 * Alignment, at any window size and zoom level:
 *  1. The picture is an SVG <image> placed at (0, 0) with the image's natural size, and
 *     the highlight/route overlay is drawn in the SAME <svg>. Image pixel (x, y) and
 *     overlay coordinate (x, y) are therefore the same point by construction.
 *  2. viewBox = map.view selects the drawing (trims the empty page border) and
 *     preserveAspectRatio="xMidYMid meet" scales it to fit without cropping or stretching.
 *  3. Zoom/pan is ONE transform on the wrapper around the <svg>, so it cannot break (1).
 *
 * `overlay`  SVG elements in image pixel coordinates (highlight, route).
 * `status`   short text in the toolbar (directions or staff message).
 * `actions`  extra controls for the toolbar (e.g. the step-free option).
 */
export function FloorMap({
  map = SHA_LEVEL_3,
  overlay,
  status,
  actions,
}: {
  map?: MapDefinition;
  overlay?: ReactNode;
  status?: ReactNode;
  actions?: ReactNode;
}) {
  const { view, viewport, zoomIn, zoomOut, reset, handlers } = useMapView();
  const zoomed = view.scale > 1;
  const { x, y, width, height } = map.view;

  return (
    <figure
      aria-labelledby="floor-map-label"
      className="flex min-h-[26rem] flex-col gap-2 rounded-3xl border border-otu-line bg-white p-2.5 kiosk:min-h-0"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-1">
        <figcaption
          id="floor-map-label"
          className="shrink-0 rounded-lg bg-otu-navy px-3 py-1.5 text-base font-bold uppercase tracking-wide text-white"
        >
          {map.label}
        </figcaption>
        <div className="min-w-[12rem] flex-1">{status}</div>
        <div className="flex items-center gap-2">
          {actions}
          <div role="group" aria-label="Map zoom" className="flex gap-1.5">
            <button type="button" className={CONTROL} onClick={zoomOut} disabled={view.scale <= MIN_SCALE} aria-label="Zoom out">
              −
            </button>
            <button type="button" className={CONTROL} onClick={zoomIn} disabled={view.scale >= MAX_SCALE} aria-label="Zoom in">
              +
            </button>
            <button type="button" className={`${CONTROL} px-3 text-base`} onClick={reset} disabled={!zoomed}>
              Reset
            </button>
          </div>
        </div>
      </div>

      <div
        ref={viewport}
        tabIndex={0}
        role="region"
        aria-label={`${map.label} map. When zoomed in, drag or use the arrow keys to move around.`}
        data-testid="floor-map-canvas"
        className={`relative min-h-[18rem] flex-1 overflow-hidden rounded-2xl bg-otu-sky/60 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 kiosk:min-h-0 ${
          zoomed ? "cursor-grab touch-none" : ""
        }`}
        {...handlers}
      >
        <div
          data-testid="floor-map-layer"
          className="absolute inset-0 origin-top-left"
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}
        >
          <svg
            data-testid="floor-map-overlay"
            role="img"
            aria-label={map.alt}
            viewBox={`${x} ${y} ${width} ${height}`}
            preserveAspectRatio="xMidYMid meet"
            className="pointer-events-none absolute inset-0 h-full w-full select-none"
          >
            <image
              data-testid="floor-map-image"
              href={map.src}
              x={0}
              y={0}
              width={map.width}
              height={map.height}
              preserveAspectRatio="none"
            />
            <g aria-hidden="true">{overlay}</g>
          </svg>
        </div>
      </div>
    </figure>
  );
}
