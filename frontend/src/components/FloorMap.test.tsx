import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { clampView, zoomAround } from "@/hooks/useMapView";

import { SHA_LEVEL_3_PLAN } from "@/lib/map/shaLevel3";

import { FloorMap, SHA_LEVEL_3 } from "./FloorMap";

describe("<FloorMap />", () => {
  it("shows the whole original map with a descriptive alt text and label", () => {
    render(<FloorMap />);
    const image = screen.getByRole("img", { name: /Floor map of the Shaw building, level 3/ });
    expect(screen.getByTestId("floor-map-image").getAttribute("href")).toContain("sha-level-3-v2.png");
    expect(image.getAttribute("preserveAspectRatio")).toBe("xMidYMid meet"); // fit, never stretched
    expect(screen.getByRole("figure", { name: "SHA – Level 03" })).toBeInTheDocument();
  });

  it("declares the map image's real pixel size (the overlay coordinate system)", () => {
    // A PNG stores width and height as big-endian 32-bit integers at bytes 16-23
    // (inside the IHDR chunk). If the image is ever replaced with a different size,
    // this fails until the map geometry is re-measured.
    const png = readFileSync(resolve(process.cwd(), "public", SHA_LEVEL_3.src.slice(1)));
    expect(png.readUInt32BE(16)).toBe(SHA_LEVEL_3.width);
    expect(png.readUInt32BE(20)).toBe(SHA_LEVEL_3.height);
  });

  it("draws the image and the overlay in ONE svg, in the image's own pixel coordinates", () => {
    render(<FloorMap />);
    const svg = screen.getByTestId("floor-map-overlay");
    const image = screen.getByTestId("floor-map-image");
    expect(svg).toContainElement(image);
    expect([image.getAttribute("x"), image.getAttribute("y")]).toEqual(["0", "0"]);
    expect(image.getAttribute("width")).toBe(String(SHA_LEVEL_3.width));
    expect(image.getAttribute("height")).toBe(String(SHA_LEVEL_3.height));
    const { x, y, width, height } = SHA_LEVEL_3.view;
    expect(svg.getAttribute("viewBox")).toBe(`${x} ${y} ${width} ${height}`);
  });

  it("trims only empty page border: the whole drawing and every room stays in view", () => {
    const v = SHA_LEVEL_3.view;
    const inView = (r: { x: number; y: number; width: number; height: number }) =>
      r.x >= v.x && r.y >= v.y && r.x + r.width <= v.x + v.width && r.y + r.height <= v.y + v.height;
    // Ink of the drawing (walls, labels, "Entrance to test center" text) measured 2026-11-24.
    expect(inView({ x: 64, y: 57, width: 1349 - 64, height: 1071 - 57 })).toBe(true);
    for (const place of SHA_LEVEL_3_PLAN.places) expect(inView(place.outline), place.id).toBe(true);
    for (const node of SHA_LEVEL_3_PLAN.nodes) expect(inView({ ...node, width: 0, height: 0 }), node.id).toBe(true);
    expect(v.x >= 0 && v.y >= 0 && v.x + v.width <= SHA_LEVEL_3.width && v.y + v.height <= SHA_LEVEL_3.height).toBe(true);
  });

  it("renders overlay elements inside the shared coordinate layer", () => {
    render(<FloorMap overlay={<rect data-testid="phase5-highlight" x={10} y={10} width={50} height={50} />} />);
    expect(screen.getByTestId("floor-map-overlay")).toContainElement(
      screen.getByTestId("phase5-highlight"),
    );
  });

  it("zooms and pans the image and overlay together as one layer", () => {
    render(<FloorMap overlay={<circle data-testid="dot" cx={1} cy={1} r={1} />} />);
    const layer = screen.getByTestId("floor-map-layer");
    // Both the picture and the overlay live inside the one transformed layer.
    expect(layer).toContainElement(screen.getByRole("img", { name: /Floor map/ }));
    expect(layer).toContainElement(screen.getByTestId("floor-map-overlay"));
    expect(layer.style.transform).toMatch(/scale\(1\)$/);

    expect(screen.getByRole("button", { name: "Zoom out" })).toBeDisabled(); // already at 1x
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(layer.style.transform).toContain("scale(1.5)");
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(layer.style.transform).toContain("scale(3)"); // capped
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(layer.style.transform).toMatch(/scale\(1\)$/);
  });

  it("supports keyboard zoom on the focused map", () => {
    render(<FloorMap />);
    const canvas = screen.getByTestId("floor-map-canvas");
    fireEvent.keyDown(canvas, { key: "+" });
    expect(screen.getByTestId("floor-map-layer").style.transform).toContain("scale(1.5)");
    fireEvent.keyDown(canvas, { key: "0" });
    expect(screen.getByTestId("floor-map-layer").style.transform).toContain("scale(1)");
  });
});

describe("map view maths", () => {
  it("keeps the zoomed map covering the viewport (no empty edges)", () => {
    expect(clampView({ scale: 2, x: 50, y: 50 }, 1000, 800)).toEqual({ scale: 2, x: 0, y: 0 });
    expect(clampView({ scale: 2, x: -5000, y: -5000 }, 1000, 800)).toEqual({
      scale: 2,
      x: -1000,
      y: -800,
    });
    expect(clampView({ scale: 9, x: 0, y: 0 }, 100, 100).scale).toBe(3);
  });

  it("zooms around a point so that point stays under the finger", () => {
    const before = { scale: 1, x: 0, y: 0 };
    const after = zoomAround(before, 2, 300, 200);
    // The map point under (300, 200) before zooming is still under it afterwards.
    const mapPointBefore = (300 - before.x) / before.scale;
    const mapPointAfter = (300 - after.x) / after.scale;
    expect(mapPointAfter).toBeCloseTo(mapPointBefore);
  });
});
