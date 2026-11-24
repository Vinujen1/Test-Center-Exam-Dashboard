"use client";

import { useCallback, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

export const MIN_SCALE = 1;
export const MAX_SCALE = 3;
const STEP = 1.5;
const PAN_STEP = 80; // px per arrow-key press

export type MapView = { scale: number; x: number; y: number };
const IDENTITY: MapView = { scale: 1, x: 0, y: 0 };

/**
 * Keep the zoomed content covering the viewport: with transform-origin at the top-left,
 * a layer scaled by s is s*W wide, so its left edge may move between W - s*W and 0.
 */
export function clampView(view: MapView, width: number, height: number): MapView {
  const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, view.scale));
  const clamp = (value: number, size: number) => Math.min(0, Math.max(size - size * scale, value));
  return { scale, x: clamp(view.x, width), y: clamp(view.y, height) };
}

/** Zoom by `factor` keeping the point (px, py) of the viewport fixed under the finger. */
export function zoomAround(view: MapView, factor: number, px: number, py: number): MapView {
  const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, view.scale * factor));
  const ratio = scale / view.scale;
  return { scale, x: px - (px - view.x) * ratio, y: py - (py - view.y) * ratio };
}

/**
 * Zoom and pan state for the floor map.
 *
 * The SAME CSS transform is applied to one wrapper that contains both the <img> and
 * the <svg> overlay, so they can never drift apart: highlights stay on their rooms at
 * every zoom level and window size.
 */
export function useMapView() {
  const [view, setView] = useState<MapView>(IDENTITY);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{ pointerId: number; x: number; y: number } | null>(null);

  const size = () => {
    const el = viewport.current;
    return { width: el?.clientWidth ?? 0, height: el?.clientHeight ?? 0 };
  };

  const zoomBy = useCallback((factor: number) => {
    const { width, height } = size();
    setView((v) => clampView(zoomAround(v, factor, width / 2, height / 2), width, height));
  }, []);

  const panBy = useCallback((dx: number, dy: number) => {
    const { width, height } = size();
    setView((v) => clampView({ ...v, x: v.x + dx, y: v.y + dy }, width, height));
  }, []);

  const reset = useCallback(() => setView(IDENTITY), []);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (view.scale === 1) return; // nothing to pan at full view
    drag.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const start = drag.current;
    if (!start || start.pointerId !== event.pointerId) return;
    drag.current = { ...start, x: event.clientX, y: event.clientY };
    panBy(event.clientX - start.x, event.clientY - start.y);
  };
  const onPointerUp = () => {
    drag.current = null;
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [PAN_STEP, 0],
      ArrowRight: [-PAN_STEP, 0],
      ArrowUp: [0, PAN_STEP],
      ArrowDown: [0, -PAN_STEP],
    };
    if (event.key in moves) {
      event.preventDefault();
      panBy(...moves[event.key]);
    } else if (event.key === "+" || event.key === "=") {
      zoomBy(STEP);
    } else if (event.key === "-") {
      zoomBy(1 / STEP);
    } else if (event.key === "0") {
      reset();
    }
  };

  return {
    view,
    viewport,
    zoomIn: () => zoomBy(STEP),
    zoomOut: () => zoomBy(1 / STEP),
    reset,
    handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp, onKeyDown },
  };
}
