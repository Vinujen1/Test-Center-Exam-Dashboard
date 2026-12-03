import type { ReactNode } from "react";

import type { Exam } from "@/lib/api";
import { SEE_STAFF } from "@/lib/copy";
import { examChoiceLabel, formatExamTime, formatLocation, orNotProvided } from "@/lib/display";

import { AlertIcon, BookIcon, CalendarIcon, IdCardIcon, PinIcon } from "./icons";

export const NOT_ON_MAP = "This location is not shown on the map. " + SEE_STAFF;

function InfoRow({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-4 px-4 py-2.5 short:gap-3 short:py-1.5">
      <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-otu-sky text-otu-blue short:h-10 short:w-10">
        {icon}
      </span>
      <div className="min-w-0">
        <dt className="text-base font-semibold uppercase tracking-wide text-otu-navy/75 short:text-sm">{label}</dt>
        <dd className="text-2xl font-bold leading-snug break-words short:text-xl">{children}</dd>
      </div>
    </div>
  );
}

/**
 * Left-hand panel of the results screen: the selected exam's permitted fields, with the
 * assigned room as the dominant element. The student's name, seat, faculty,
 * accommodation and comments are never part of the API response, so they cannot appear.
 *
 * `destination` = the name of the place highlighted on the map ("SHA 356", "Test Centre",
 * "SAS Hallway"), or null when the location is not on the map.
 * Missing values read "Not provided"; a missing room shows the staff message instead of
 * a location, and a room the map cannot show says so rather than implying a highlight.
 */
export function ExamInformation({
  studentNumber,
  exam,
  destination,
}: {
  studentNumber: string;
  exam: Exam;
  destination: string | null;
}) {
  const onMap = destination !== null;
  const hasRoom = exam.location !== null;
  // Non-breaking space before the dash: a wrapped name reads "Test Centre –" / "Room 14".
  // A bare area/room ("SAS", "Test Center") shows the map's name for it ("SAS Hallway",
  // "Test Centre"). With a room reference ("Test Center – Room 14") the published wording
  // is kept, so no detail from the schedule is lost. Unknown locations keep their text.
  const label =
    onMap && exam.location !== null && exam.location.room === null
      ? destination
      : formatLocation(exam.location);
  const room = label.replace(" – ", " – ");
  return (
    <dl className="flex grow flex-col gap-3 short:gap-2">
      <div className="divide-y divide-otu-line rounded-3xl border border-otu-line bg-white py-1">
        <InfoRow icon={<IdCardIcon className="h-7 w-7" />} label="Student Number">
          <span className="font-mono tracking-wider">{studentNumber}</span>
        </InfoRow>
        <InfoRow icon={<BookIcon className="h-7 w-7" />} label="Course">
          {orNotProvided(exam.course_code)}
          <span className="block text-lg font-normal leading-snug short:text-base">
            {orNotProvided(exam.course_title)}
          </span>
        </InfoRow>
        <InfoRow icon={<CalendarIcon className="h-7 w-7" />} label="Exam Time">
          {formatExamTime(exam)}
        </InfoRow>
      </div>

      {hasRoom ? (
        // White card, orange accent, navy room name (~13:1 contrast). "@container" lets the
        // room name size itself from the CARD's width (cqi units), so it always fits.
        <div
          data-testid="exam-room"
          className="@container flex max-h-[24rem] grow flex-col justify-center rounded-3xl border-2 border-l-[12px] border-otu-orange/35 border-l-otu-orange bg-white px-6 py-5 shadow-sm short:py-3"
        >
          <dt className="flex items-center gap-2 text-lg font-bold uppercase tracking-[0.16em] text-otu-navy/80">
            <PinIcon className="h-7 w-7 shrink-0 text-otu-orange" />
            Your exam room
          </dt>
          <dd
            data-testid="exam-room-name"
            className={`mt-1 font-black leading-[1.05] tracking-tight text-balance text-otu-navy [overflow-wrap:anywhere] ${roomNameSize(room)}`}
          >
            {room}
          </dd>
          {onMap ? null : (
            <dd className="mt-3 text-base font-semibold leading-snug text-otu-navy/85">
              {NOT_ON_MAP}
            </dd>
          )}
        </div>
      ) : (
        <div
          data-testid="exam-room"
          className="flex max-h-[24rem] grow flex-col justify-center rounded-3xl border-2 border-otu-orange bg-otu-orange-soft px-6 py-5 short:py-3"
        >
          <dt className="flex items-center gap-2 text-lg font-bold uppercase tracking-[0.16em]">
            <AlertIcon className="h-7 w-7 shrink-0 text-otu-orange" />
            Your exam room
          </dt>
          <dd className="mt-2 text-3xl font-bold leading-snug">{SEE_STAFF}</dd>
        </div>
      )}
    </dl>
  );
}

/**
 * Room-name size: as large as the card allows. cqi = 1% of the card's width; the vh cap
 * keeps short laptop screens (1366x768, 1280x720) from overflowing vertically. Longer
 * names get a smaller scale and wrap onto a second line instead of overflowing.
 */
function roomNameSize(name: string): string {
  if (name.length <= 10) return "text-[clamp(2.75rem,min(17cqi,9vh),6.5rem)]"; // "SHA 356"
  if (name.length <= 16) return "text-[clamp(2.25rem,min(12cqi,7.5vh),5rem)]"; // "Test Centre"
  return "text-[clamp(2rem,min(10cqi,6.5vh),4.25rem)]"; // "Test Centre – Room 14"
}

/** Choose which exam to view when a student has several. No exam is assumed "current". */
export function ExamSelector({
  exams,
  selected,
  onSelect,
}: {
  exams: Exam[];
  selected: number;
  onSelect: (index: number) => void;
}) {
  return (
    <div role="group" aria-labelledby="exam-selector-label" className="flex flex-col gap-2">
      <p id="exam-selector-label" className="text-lg font-semibold short:text-base">
        You have {exams.length} exams listed. Choose one to view:
      </p>
      {exams.map((exam, index) => (
        <button
          key={index}
          type="button"
          aria-pressed={index === selected}
          onClick={() => onSelect(index)}
          className="min-h-14 rounded-2xl border-2 border-otu-line bg-white px-5 text-left text-lg short:min-h-12 font-semibold text-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 aria-pressed:border-otu-navy aria-pressed:bg-otu-navy aria-pressed:text-white"
        >
          Exam {index + 1}: {examChoiceLabel(exam)}
        </button>
      ))}
    </div>
  );
}

export function StaffNotice({ message }: { message: string }) {
  return (
    <p
      role="alert"
      className="flex items-center gap-3 rounded-2xl border-2 border-otu-orange bg-otu-orange-soft px-5 py-3 text-xl font-semibold"
    >
      <AlertIcon className="h-8 w-8 shrink-0 text-otu-orange" />
      {message}
    </p>
  );
}
