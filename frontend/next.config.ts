import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

/**
 * Two modes, one rule: the browser always calls relative `/api/...` URLs.
 *
 *  - `next build`  -> static export to `out/`, served by FastAPI on the SAME
 *                     origin as the API. No Node.js server exists at runtime.
 *  - `next dev`    -> hot-reloading dev server on 127.0.0.1:3000 that proxies
 *                     `/api/*` to FastAPI on 127.0.0.1:8000.
 *
 * Rewrites are not supported together with `output: "export"`, so each mode
 * gets only the option it needs. See node_modules/next/dist/docs/01-app/02-guides/static-exports.md
 */
const BACKEND_DEV_ORIGIN = "http://127.0.0.1:8000";

const shared: NextConfig = {
  reactStrictMode: true,
  // Hide the on-screen Next.js dev indicator ("N" badge). Compile and runtime errors are
  // still shown in development.
  devIndicators: false,
  poweredByHeader: false,
  productionBrowserSourceMaps: false,
  images: { unoptimized: true }, // no image-optimisation server in a static export
  // Always inline the map review flag as a constant, defaulting to "false": an unset
  // variable would otherwise be left as a runtime lookup in the student bundle.
  env: { NEXT_PUBLIC_MAP_REVIEW_MODE: process.env.NEXT_PUBLIC_MAP_REVIEW_MODE ?? "false" },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default function nextConfig(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      ...shared,
      async rewrites() {
        return [{ source: "/api/:path*", destination: `${BACKEND_DEV_ORIGIN}/api/:path*` }];
      },
    };
  }
  return { ...shared, output: "export" };
}
