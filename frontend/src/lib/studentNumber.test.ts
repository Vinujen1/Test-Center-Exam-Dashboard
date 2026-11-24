import { describe, expect, it } from "vitest";

import { isCompleteStudentNumber, sanitizeStudentNumber } from "./studentNumber";
import { examChoiceLabel, formatExamTime, formatLocation, formatTime } from "./display";

describe("sanitizeStudentNumber", () => {
  it.each([
    ["999200001", "999200001"],
    ["999 200 001", "999200001"],
    ["999-200-001", "999200001"],
    ["abc12", "12"],
    ["9992000019999", "999200001"], // capped at nine
    ["９９９", ""], // full-width digits are not ASCII digits
    ["٩٩٩", ""], // Arabic-Indic digits likewise
  ])("%j -> %j", (raw, expected) => {
    expect(sanitizeStudentNumber(raw)).toBe(expected);
  });

  it("accepts only exactly nine digits as complete", () => {
    expect(isCompleteStudentNumber("999200001")).toBe(true);
    expect(isCompleteStudentNumber("99920000")).toBe(false);
    expect(isCompleteStudentNumber("")).toBe(false);
  });
});

describe("display formatting", () => {
  it.each([
    ["00:00", "12:00 AM"],
    ["09:05", "9:05 AM"],
    ["12:00", "12:00 PM"],
    ["14:30", "2:30 PM"],
    ["23:59", "11:59 PM"],
  ])("formats %s as %s", (value, expected) => {
    expect(formatTime(value)).toBe(expected);
  });

  it("uses 'Not provided' for missing values", () => {
    expect(formatTime(null)).toBe("Not provided");
    const exam = { course_code: null, course_title: null, location: null };
    expect(formatExamTime({ ...exam, start_time: null, end_time: null })).toBe("Not provided");
    expect(formatExamTime({ ...exam, start_time: "12:00", end_time: null })).toBe(
      "12:00 PM – Not provided",
    );
  });

  it("formats locations without ever inventing a room", () => {
    expect(formatLocation({ area: "SAS", room: "Room 345" })).toBe("SAS – Room 345");
    expect(formatLocation({ area: "SHA 356", room: null })).toBe("SHA 356");
    expect(formatLocation(null)).toBe("Please see Test Centre staff for assistance.");
  });

  it("labels exam choices", () => {
    const base = { course_title: null, end_time: null, location: null };
    expect(examChoiceLabel({ ...base, course_code: "MATH 1020U", start_time: "09:00" })).toBe(
      "MATH 1020U · 9:00 AM",
    );
    expect(examChoiceLabel({ ...base, course_code: null, start_time: null })).toBe(
      "Course not provided",
    );
  });
});
