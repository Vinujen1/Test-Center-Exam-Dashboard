import { KioskApp } from "@/components/KioskApp";

/**
 * The kiosk's only page. Pre-rendered to static HTML at build time (the welcome
 * screen); everything after that happens in the browser inside <KioskApp />.
 * One route means no URL ever changes, so student data never reaches the URL
 * or the browser history.
 */
export default function Home() {
  return <KioskApp />;
}
