import type { ReactNode } from "react";

import type { Exam } from "@/lib/api";
import { SEE_STAFF } from "@/lib/copy";
import { examChoiceLabel, formatExamTime, formatLocation, orNotProvided } from "@/lib/display";

import { AlertIcon, BookIcon, CalendarIcon, IdCardIcon, PinIcon } from "./icons";

function InfoCard({
  icon,
  label,
  highlight = false,
  children,
}: {
  icon: ReactNode;
  label: string;
  highlight?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={`flex items-center gap-4 rounded-2xl px-5 py-3 ${
        highlight ? "border-2 border-otu-orange bg-otu-orange-soft" : ""
      }`}
    >
      <span
        className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-2xl ${
          highlight ? "text-otu-orange" : "bg-otu-sky text-otu-blue"
        }`}
      >
        {icon}
      </span>
      <div className="min-w-0">
        <dt className="text-lg">{label}</dt>
        <dd className="text-2xl font-bold leading-snug break-words">{children}</dd>
      </div>
    </div>
  );
}

/**
 * The horizontal information band above the map (reference: "Final Exam Student Page").
 * Shows ONLY permitted fields; the student's name is deliberately absent.
 * Missing values read "Not provided"; a missing room reads the staff message.
 */
export function ExamInformation({ studentNumber, exam }: { studentNumber: string; exam: Exam }) {
  const hasRoom = exam.location !== null;
  return (
    <dl className="grid gap-3 rounded-3xl border border-otu-line bg-white p-3 sm:grid-cols-2 xl:grid-cols-4">
      <InfoCard icon={<IdCardIcon className="h-9 w-9" />} label="Student Number">
        <span className="font-mono tracking-wider">{studentNumber}</span>
      </InfoCard>
      <InfoCard icon={<BookIcon className="h-9 w-9" />} label="Course">
        {orNotProvided(exam.course_code)}
        <span className="block text-lg font-normal">{orNotProvided(exam.course_title)}</span>
      </InfoCard>
      <InfoCard icon={<CalendarIcon className="h-9 w-9" />} label="Exam Time">
        {formatExamTime(exam)}
      </InfoCard>
      <InfoCard highlight icon={<PinIcon className="h-11 w-11" />} label="Your Room">
        {hasRoom ? (
          <span className="text-3xl">{formatLocation(exam.location)}</span>
        ) : (
          <span className="text-xl">{SEE_STAFF}</span>
        )}
      </InfoCard>
    </dl>
  );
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
    <div role="group" aria-labelledby="exam-selector-label" className="flex flex-wrap items-center gap-3">
      <p id="exam-selector-label" className="text-xl font-semibold">
        You have {exams.length} exams listed. Choose one to view:
      </p>
      {exams.map((exam, index) => (
        <button
          key={index}
          type="button"
          aria-pressed={index === selected}
          onClick={() => onSelect(index)}
          className="min-h-14 rounded-2xl border-2 border-otu-line bg-white px-5 text-lg font-semibold text-otu-navy focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 aria-pressed:border-otu-navy aria-pressed:bg-otu-navy aria-pressed:text-white"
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
