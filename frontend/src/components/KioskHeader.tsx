import Image from "next/image";
import type { ReactNode } from "react";

/**
 * Navy brand header shared by both screens (matches both reference images).
 * `right` holds screen-specific content, e.g. the session countdown.
 */
export function KioskHeader({ right }: { right?: ReactNode }) {
  return (
    <header className="relative isolate overflow-hidden bg-otu-navy text-white">
      {/* Decorative blue/orange diagonal accent from the reference design. */}
      {/* Sits left of the countdown (as in the reference) so it never sits behind text. */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-y-0 right-[34rem] hidden xl:block">
        <div className="absolute -top-4 h-40 w-12 -skew-x-[35deg] bg-otu-blue" />
        <div className="absolute -top-4 left-12 h-40 w-20 -skew-x-[35deg] bg-otu-orange" />
      </div>

      <div className="relative flex flex-wrap items-center gap-x-6 gap-y-3 px-6 py-4 sm:px-10">
        <Image
          src="/brand/ontario-tech-mark.png"
          alt="Ontario Tech University logo"
          width={96}
          height={106}
          className="h-16 w-auto sm:h-20"
          loading="eager"
        />
        <div aria-hidden="true" className="hidden h-16 w-px bg-white/40 sm:block" />
        <div className="min-w-0">
          <p className="text-2xl font-bold leading-tight tracking-tight sm:text-4xl">
            Ontario Tech University
          </p>
          <p className="mt-1 text-lg sm:text-2xl">
            Test Centre <span className="text-white/60">|</span>{" "}
            <span className="font-semibold text-otu-orange">Exam Information</span>
          </p>
        </div>
        {right ? <div className="ml-auto flex items-center">{right}</div> : null}
      </div>
    </header>
  );
}

export function KioskFooter() {
  return (
    <footer className="bg-otu-navy px-6 py-3 text-center text-base text-white">
      Ontario Tech University • Student Exam Services
    </footer>
  );
}
