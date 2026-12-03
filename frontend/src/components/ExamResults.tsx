"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { useInactivityTimer } from "@/hooks/useInactivityTimer";
import type { Exam, LookupResponse } from "@/lib/api";
import { SEE_STAFF } from "@/lib/copy";
import { MAP_REVIEW_MODE } from "@/lib/map/config";
import { planNavigation } from "@/lib/map/navigation";
import { SHA_LEVEL_3_PLAN } from "@/lib/map/shaLevel3";

import { ExamInformation, ExamSelector, StaffNotice } from "./ExamInformation";
import { FloorMap } from "./FloorMap";
import { SearchIcon } from "./icons";
import { KioskHeader } from "./KioskHeader";
import { DestinationLabel, RoomHighlight, RouteArrows } from "./map/MapOverlays";
import { SessionTimer } from "./SessionTimer";
import { SESSION_TIMEOUT_SECONDS } from "./WelcomeScreen";

const EMPTY_EXAM: Exam = {
  course_code: null,
  course_title: null,
  start_time: null,
  end_time: null,
  location: null,
};

/**
 * Screen 2: header + countdown, then side by side (manager request 2026-11-24):
 * LEFT 35% exam details with a large "Your exam room" label, RIGHT 65% the full floor
 * map with the destination highlighted.
 * Data flow: response.exams[selected] feeds BOTH columns, so they always agree:
 *   left  <- ExamInformation(exam)          (text exactly as published)
 *   right <- planNavigation(plan, exam.location) -> highlight / route / message
 * Everything on the map is DERIVED from the selected exam during render; nothing is
 * stored, so switching exams can never leave the previous exam's route on screen.
 */
export function ExamResults({
  response,
  onEndSession,
}: {
  response: LookupResponse;
  onEndSession: () => void;
}) {
  const [selected, setSelected] = useState(0);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const secondsLeft = useInactivityTimer({
    enabled: true,
    timeoutSeconds: SESSION_TIMEOUT_SECONDS,
    onTimeout: onEndSession,
  });

  // Move focus to the new screen so keyboard and screen-reader users start here.
  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true });
  }, []);

  const exams = response.exams;
  const exam = exams[selected] ?? EMPTY_EXAM;
  const showStaff = response.needs_staff || exams.length === 0;

  const navigation = useMemo(
    () =>
      // No step-free option is offered to students (removed 2026-11-24); no route is ever
      // labelled accessible. The engine still supports it for when routes are verified.
      planNavigation(SHA_LEVEL_3_PLAN, exam.location, {
        stepFree: false,
        reviewMode: MAP_REVIEW_MODE,
      }),
    [exam.location],
  );

  return (
    <div className="flex min-h-dvh flex-col kiosk:h-dvh kiosk:overflow-hidden">
      <KioskHeader compact right={<SessionTimer secondsLeft={secondsLeft} />} />
      {/* Kiosk-sized screens: two columns, 35% exam details | 65% map, filling the
          viewport height exactly (no page scroll). minmax(0, …) lets each column shrink
          below its content's natural width, so long text wraps instead of pushing the
          map off-screen. Smaller screens: the columns stack and the page scrolls. */}
      <main className="grid flex-1 gap-4 px-4 py-3 sm:px-6 kiosk:min-h-0 kiosk:grid-cols-[minmax(0,35fr)_minmax(0,65fr)] kiosk:grid-rows-[minmax(0,1fr)] kiosk:gap-5">
        <section aria-labelledby="exam-info-heading" className="flex flex-col gap-3 kiosk:min-h-0">
          {/* Visually hidden but announced, and the focus target when this screen opens. */}
          <h1 id="exam-info-heading" ref={headingRef} tabIndex={-1} className="sr-only">
            Your exam information
          </h1>

          {/* Scrolls only in the rare case it cannot fit (many exams + staff notice on a
              short screen); New Student Search below it always stays visible. */}
          <div className="flex flex-col gap-3 short:gap-2 kiosk:min-h-0 kiosk:flex-1 kiosk:overflow-y-auto">
            {exams.length > 1 ? (
              <ExamSelector exams={exams} selected={selected} onSelect={setSelected} />
            ) : null}
            {showStaff ? <StaffNotice message={response.message ?? SEE_STAFF} /> : null}
            <ExamInformation
              studentNumber={response.student_number}
              exam={exam}
              destination={navigation.highlight?.name ?? null}
            />
          </div>

          <button
            type="button"
            onClick={onEndSession}
            className="flex min-h-14 shrink-0 items-center justify-center gap-2 rounded-2xl border-2 border-otu-navy bg-white px-6 text-xl font-semibold text-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40"
          >
            <SearchIcon className="h-6 w-6" />
            New Student Search
          </button>
        </section>

        <FloorMap
          // New exam -> fresh map view (zoom/pan reset) and fresh overlay.
          key={selected}
          overlay={
            <>
              {navigation.highlight ? <RoomHighlight place={navigation.highlight} /> : null}
              {navigation.highlight ? <DestinationLabel place={navigation.highlight} /> : null}
              {navigation.route ? (
                <RouteArrows
                  route={navigation.route}
                  variant={navigation.routeStatus === "review" ? "review" : "verified"}
                />
              ) : null}
            </>
          }
          status={
            <p
              role="status"
              data-testid="map-status"
              data-route-status={navigation.routeStatus}
              className="text-base font-medium leading-snug text-otu-navy/85 short:text-sm"
            >
              {navigation.message}
            </p>
          }
        />
      </main>
    </div>
  );
}
