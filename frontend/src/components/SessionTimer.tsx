import { TimerIcon } from "./icons";

export const WARNING_SECONDS = 10;

function formatCountdown(seconds: number): string {
  const safe = Math.max(0, seconds);
  return `${Math.floor(safe / 60)}:${String(safe % 60).padStart(2, "0")}`;
}

/**
 * Visible "Returning to Check-In in 0:56" countdown for the header.
 *
 * role="timer" is NOT announced every second (that would be unbearable for a
 * screen-reader user). A separate polite live region speaks ONCE when the last
 * ten seconds start, telling the student how to stay.
 *
 * Layout stability: the header has no spare room (an extra line made it taller and
 * re-centred the branding; on narrow iPads it wrapped the timer onto a new row). So the
 * warning REPLACES the label in the same grid cell instead of adding a line. Both are
 * always rendered; the cell takes the size of the larger one and the inactive one is
 * `invisible` (visibility: hidden: keeps its space, hidden from screen readers too).
 * The warning text must stay no wider than the label (checked in a real browser).
 */
export function SessionTimer({ secondsLeft }: { secondsLeft: number }) {
  const warning = secondsLeft <= WARNING_SECONDS;
  return (
    <div className="flex items-center gap-4 border-white/40 sm:border-l sm:pl-8">
      <TimerIcon className="h-12 w-12 shrink-0" />
      <div>
        <div className="grid">
          <p
            className={`col-start-1 row-start-1 text-lg leading-tight ${warning ? "invisible" : ""}`}
          >
            Returning to Check-In in
          </p>
          <p
            className={`col-start-1 row-start-1 text-lg leading-tight ${warning ? "" : "invisible"}`}
          >
            Touch to keep viewing.
          </p>
        </div>
        <p
          role="timer"
          aria-label={`${secondsLeft} seconds until the screen clears`}
          className="text-5xl font-bold tabular-nums leading-none text-otu-orange"
        >
          {formatCountdown(secondsLeft)}
        </p>
      </div>
      <p className="sr-only" aria-live="polite">
        {warning ? "Less than ten seconds left. Touch the screen to keep viewing your exam." : ""}
      </p>
    </div>
  );
}
