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
import { ArrowLeftIcon } from "./icons";
import { KioskHeader } from "./KioskHeader";
import { RoomHighlight, RouteArrows } from "./map/MapOverlays";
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
 * Screen 2 (reference: "Final Exam Student Page.png"):
 * header + countdown, exam information band, floor map with destination and route.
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
  const [stepFree, setStepFree] = useState(false);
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
      planNavigation(SHA_LEVEL_3_PLAN, exam.location, { stepFree, reviewMode: MAP_REVIEW_MODE }),
    [exam.location, stepFree],
  );
  const hasRoute = navigation.route !== null;

  return (
    <div className="flex min-h-dvh flex-col kiosk:h-dvh kiosk:overflow-hidden">
      <KioskHeader right={<SessionTimer secondsLeft={secondsLeft} />} />
      <main className="flex flex-1 flex-col gap-3 px-4 py-3 kiosk:min-h-0 sm:px-8">
        {/* Visually hidden (the reference has no title row) but announced, and the
            focus target when this screen opens. */}
        <h1 ref={headingRef} tabIndex={-1} className="sr-only">
          Your exam information
        </h1>

        <div className="flex flex-wrap items-center gap-3">
          {exams.length > 1 ? (
            <ExamSelector exams={exams} selected={selected} onSelect={setSelected} />
          ) : null}
          <button
            type="button"
            onClick={onEndSession}
            className="ml-auto flex min-h-14 items-center gap-2 rounded-2xl border-2 border-otu-navy bg-white px-6 text-xl font-semibold text-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40"
          >
            <ArrowLeftIcon className="h-6 w-6" />
            Back to Check-In
          </button>
        </div>

        {showStaff ? <StaffNotice message={response.message ?? SEE_STAFF} /> : null}
        <ExamInformation studentNumber={response.student_number} exam={exam} />

        <FloorMap
          // New exam -> fresh map view (zoom/pan reset) and fresh overlay.
          key={selected}
          overlay={
            <>
              {navigation.highlight ? <RoomHighlight place={navigation.highlight} /> : null}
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
              className={`text-lg font-semibold leading-snug ${
                hasRoute && navigation.routeStatus === "verified" ? "text-otu-navy" : "text-otu-navy/90"
              }`}
            >
              {navigation.message}
            </p>
          }
          actions={
            navigation.highlight ? (
              <button
                type="button"
                aria-pressed={stepFree}
                onClick={() => setStepFree((on) => !on)}
                className="flex min-h-14 items-center rounded-xl border-2 border-otu-line bg-white px-4 text-lg font-semibold text-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 aria-pressed:border-otu-navy aria-pressed:bg-otu-navy aria-pressed:text-white"
              >
                Step-free route
              </button>
            ) : null
          }
        />
      </main>
    </div>
  );
}
