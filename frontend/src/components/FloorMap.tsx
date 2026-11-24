"use client";

import Image from "next/image";
import type { ReactNode } from "react";

import { MAX_SCALE, MIN_SCALE, useMapView } from "@/hooks/useMapView";

export type MapDefinition = {
  src: string;
  width: number; // natural pixel size of the image = the overlay coordinate system
  height: number;
  label: string;
  alt: string;
};

/** The original SHA Level 3 map supplied by the Test Centre, used uncropped. */
export const SHA_LEVEL_3: MapDefinition = {
  src: "/maps/sha-level-3.png",
  width: 1412,
  height: 1114,
  label: "SHA – Level 03",
  alt:
    "Floor map of the Shaw building, level 3: rooms SHA 313 to SHA 362, the SAS hallway, " +
    "the main corridor, the Test Centre (SHA 344) and its entrance, stairs, washrooms and the lift. " +
    "The 'here' marker shows this kiosk.",
};

const CONTROL =
  "flex h-14 min-w-14 items-center justify-center rounded-xl border-2 border-otu-line bg-white px-3 text-2xl font-bold text-otu-navy " +
  "focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 disabled:opacity-40";

/**
 * Full floor map with zoom/pan and an SVG overlay in the image's own pixel space.
 *
 * Alignment, at any window size and zoom level:
 *  1. <img> uses object-fit: contain and <svg> uses preserveAspectRatio="xMidYMid meet"
 *     with viewBox = the image's natural size. Both fit the SAME box the SAME way, so
 *     image pixel (x, y) and overlay coordinate (x, y) are the same screen point.
 *  2. Zoom/pan is ONE transform on the wrapper holding both layers, so it moves them
 *     together and cannot break (1).
 *
 * `overlay`  SVG elements in image pixel coordinates (highlight, route).
 * `status`   text shown above the map (directions or staff message).
 * `actions`  extra controls for the header row (e.g. the step-free toggle).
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

  return (
    <figure
      aria-labelledby="floor-map-label"
      className="flex min-h-[22rem] flex-1 flex-col gap-2 rounded-3xl border border-otu-line bg-white p-3 kiosk:min-h-0 sm:p-4"
    >
      <div className="flex flex-wrap items-center gap-3">
        <figcaption
          id="floor-map-label"
          className="rounded-xl bg-otu-navy px-5 py-2 text-xl font-bold uppercase text-white"
        >
          {map.label}
        </figcaption>
        <div className="min-w-0 flex-1">{status}</div>
        {actions}
        <div role="group" aria-label="Map zoom" className="flex gap-2">
          <button type="button" className={CONTROL} onClick={zoomOut} disabled={view.scale <= MIN_SCALE} aria-label="Zoom out">
            −
          </button>
          <button type="button" className={CONTROL} onClick={zoomIn} disabled={view.scale >= MAX_SCALE} aria-label="Zoom in">
            +
          </button>
          <button type="button" className={`${CONTROL} text-lg`} onClick={reset} disabled={!zoomed}>
            Reset
          </button>
        </div>
      </div>

      <div
        ref={viewport}
        tabIndex={0}
        role="region"
        aria-label={`${map.label} map. When zoomed in, drag or use the arrow keys to move around.`}
        data-testid="floor-map-canvas"
        className={`relative min-h-[18rem] flex-1 overflow-hidden rounded-2xl focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 kiosk:min-h-0 ${
          zoomed ? "cursor-grab touch-none" : ""
        }`}
        {...handlers}
      >
        <div
          data-testid="floor-map-layer"
          className="absolute inset-0 origin-top-left"
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}
        >
          <Image
            src={map.src}
            alt={map.alt}
            fill
            sizes="100vw"
            loading="eager"
            draggable={false}
            className="select-none object-contain"
          />
          <svg
            data-testid="floor-map-overlay"
            viewBox={`0 0 ${map.width} ${map.height}`}
            preserveAspectRatio="xMidYMid meet"
            aria-hidden="true"
            focusable="false"
            className="pointer-events-none absolute inset-0 h-full w-full"
          >
            {overlay}
          </svg>
        </div>
      </div>
    </figure>
  );
}
