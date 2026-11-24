import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

/**
 * STAFF portal (Phase 7A). Separate app from the student kiosk.
 *  - `next build` -> static export in out/, served by the STAFF FastAPI app
 *                    (python -m app.admin) on 127.0.0.1:8100, same origin as its API.
 *  - `next dev`   -> 127.0.0.1:3100, proxying /api to the staff API on :8100.
 * trailingSlash: every page exports as <page>/index.html, which FastAPI serves directly.
 */
const STAFF_API_DEV_ORIGIN = "http://127.0.0.1:8100";

const shared: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
  trailingSlash: true,
  images: { unoptimized: true },
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
    },
  },
};

export default function nextConfig(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      ...shared,
      async rewrites() {
        return [{ source: "/api/:path*", destination: `${STAFF_API_DEV_ORIGIN}/api/:path*` }];
      },
    };
  }
  return { ...shared, output: "export" };
}
