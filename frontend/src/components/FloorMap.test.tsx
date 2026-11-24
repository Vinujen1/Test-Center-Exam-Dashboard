import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { clampView, zoomAround } from "@/hooks/useMapView";

import { FloorMap, SHA_LEVEL_3 } from "./FloorMap";

describe("<FloorMap />", () => {
  it("shows the whole original map with a descriptive alt text and label", () => {
    render(<FloorMap />);
    const image = screen.getByRole("img", { name: /Floor map of the Shaw building, level 3/ });
    expect(image.getAttribute("src")).toContain("sha-level-3.png");
    expect(image.className).toContain("object-contain"); // scaled to fit, never cropped
    expect(screen.getByRole("figure", { name: "SHA – Level 03" })).toBeInTheDocument();
  });

  it("provides an overlay layer in the image's own pixel coordinates", () => {
    render(<FloorMap />);
    const overlay = screen.getByTestId("floor-map-overlay");
    expect(overlay.getAttribute("viewBox")).toBe(
      `0 0 ${SHA_LEVEL_3.width} ${SHA_LEVEL_3.height}`,
    );
    expect(overlay.getAttribute("preserveAspectRatio")).toBe("xMidYMid meet");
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
