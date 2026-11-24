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
 */
export function SessionTimer({ secondsLeft }: { secondsLeft: number }) {
  const warning = secondsLeft <= WARNING_SECONDS;
  return (
    <div className="flex items-center gap-4 border-white/40 sm:border-l sm:pl-8">
      <TimerIcon className="h-12 w-12 shrink-0" />
      <div>
        <p className="text-lg leading-tight">Returning to Check-In in</p>
        <p
          role="timer"
          aria-label={`${secondsLeft} seconds until the screen clears`}
          className="text-5xl font-bold tabular-nums leading-none text-otu-orange"
        >
          {formatCountdown(secondsLeft)}
        </p>
        {warning ? (
          <p className="mt-1 text-base text-white">Touch the screen to keep viewing.</p>
        ) : null}
      </div>
      <p className="sr-only" aria-live="polite">
        {warning ? "Less than ten seconds left. Touch the screen to keep viewing your exam." : ""}
      </p>
    </div>
  );
}
