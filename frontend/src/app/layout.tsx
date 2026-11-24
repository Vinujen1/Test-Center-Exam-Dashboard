import type { Metadata, Viewport } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "Exam Information | Ontario Tech Test Centre",
  description: "Test Centre exam information kiosk",
  // A kiosk page must never be indexed, even if it is ever reachable by mistake.
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  // Zoom is NOT disabled here: low-vision students may need it (WCAG 1.4.4).
  // Kiosk zoom behaviour is decided in Phase 4 / Edge kiosk policy.
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">{children}</body>
    </html>
  );
}
