"use client";

import { useEffect, useRef, useState } from "react";

/** Interactions that count as "someone is using the kiosk". */
const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart"] as const;
const TICK_MS = 250;

type Options = {
  enabled: boolean;
  timeoutSeconds: number;
  onTimeout: () => void;
};

/**
 * Counts down while `enabled`; any interaction restarts the countdown.
 * Returns the whole seconds left (for the visible countdown).
 *
 * - performance.now() is a monotonic clock: a Windows clock adjustment mid-session
 *   neither ends the session early nor extends it.
 * - The remaining time is recomputed from the clock on every tick, so a delayed or
 *   throttled timer can never make a session last longer than it should.
 * - Screens that use this hook are remounted per session (React `key`), so the
 *   countdown always starts from `timeoutSeconds` for a new student.
 */
export function useInactivityTimer({ enabled, timeoutSeconds, onTimeout }: Options): number {
  const [secondsLeft, setSecondsLeft] = useState(timeoutSeconds);
  const onTimeoutRef = useRef(onTimeout);

  useEffect(() => {
    onTimeoutRef.current = onTimeout;
  }, [onTimeout]);

  useEffect(() => {
    if (!enabled) return;
    const timeoutMs = timeoutSeconds * 1000;
    let deadline = performance.now() + timeoutMs;
    let lastTickWall = Date.now();

    const restart = () => {
      deadline = performance.now() + timeoutMs;
      setSecondsLeft(timeoutSeconds);
    };
    const tick = () => {
      const remainingMs = deadline - performance.now();
      // Laptop sleep / closed lid: timers stop, and the monotonic clock may not count
      // the time asleep. If the wall clock shows the page was suspended for longer than
      // the whole timeout, the session is over. (A large forward clock jump also ends
      // it early: the privacy-safe direction.)
      const suspendedMs = Date.now() - lastTickWall;
      lastTickWall = Date.now();
      if (remainingMs <= 0 || suspendedMs > timeoutMs) {
        window.clearInterval(interval);
        onTimeoutRef.current();
        return;
      }
      setSecondsLeft(Math.ceil(remainingMs / 1000));
    };

    const interval = window.setInterval(tick, TICK_MS);
    for (const name of ACTIVITY_EVENTS) {
      window.addEventListener(name, restart, { passive: true, capture: true });
    }
    return () => {
      window.clearInterval(interval);
      for (const name of ACTIVITY_EVENTS) {
        window.removeEventListener(name, restart, { capture: true });
      }
    };
  }, [enabled, timeoutSeconds]);

  return secondsLeft;
}
