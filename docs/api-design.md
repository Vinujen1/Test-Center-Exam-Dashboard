# API Design

The kiosk's only data endpoint. Served by FastAPI on `127.0.0.1`, same origin as
the UI. Implementation: `backend/app/api/lookup.py`; client:
`frontend/src/lib/api.ts` (which mirrors these types and validates every response).

## `POST /api/v1/lookup`

**Request** (`Content-Type: application/json`; anything else is 422):

```json
{ "student_number": "999200001" }
```

- Must be a JSON **string** (a number is rejected so digits can never be lost).
- At most 32 characters; surrounding spaces are trimmed; then exactly nine ASCII digits
  (the same `normalize_student_number` rule the spreadsheet parser uses).
- No other fields are allowed.

**Response 200** (same shape whether found or not):

```json
{
  "status": "found",
  "student_number": "999200002",
  "exams": [
    {
      "course_code": "SOFE 3980U",
      "course_title": "Software Quality",
      "start_time": "14:00",
      "end_time": "17:00",
      "location": { "area": "SAS", "room": "Room 345" }
    }
  ],
  "needs_staff": false,
  "message": null
}
```

| Field | Notes |
|---|---|
| `status` | `"found"` or `"not_found"` |
| `student_number` | echo of the validated input, never read from the sheet |
| `exams[]` | sorted by start time; empty when not found |
| `course_code`, `course_title` | `null` if missing in the sheet -> UI shows "Not provided" |
| `start_time`, `end_time` | `"HH:MM"` 24-hour, or `null` |
| `location` | `{area, room}`; `room` only for an explicit room reference, never a seat; `null` -> staff message |
| `needs_staff` | true for not found, conflicting records, end-before-start, or any exam without a room |
| `message` | not-found or see-staff wording when relevant |

Never present in any response: names, seats or workstations, accommodation, faculty,
comments, or any other student.

**Errors**

| Status | When | Body |
|---|---|---|
| 422 | invalid input, extra field, non-JSON body | `{"detail": "Please enter a valid nine-digit student number."}`; the input is never echoed |
| 429 | more than 30 requests (any outcome) in the last rolling 60 s for the kiosk | fixed message; `Retry-After: <seconds>` |
| 503 | no valid schedule loaded | fixed "not available, see staff" message |
| 405 | any method other than POST | |
| 400 | `Host` header other than 127.0.0.1 / localhost | |

Every response carries `Cache-Control: no-store`, CSP, `X-Content-Type-Options`,
`X-Frame-Options`, `Referrer-Policy` and `Permissions-Policy`.

## Design decisions

- **POST, not GET**, so the number is never in a URL, access log, history or cache.
- **200 for not found**, with the same shape: one UI code path; rate limiting, not
  hiding, is the defence against enumeration.
- **No failed-lookup lockout**: the kiosk is one shared client, so lockouts would
  punish the next student. One rolling window caps automated use.
- **Frontend runtime validation**: the UI copies only known fields from the response
  and refuses a response whose `student_number` differs from what it sent.

## Floor-map data (frontend only, no API)

Room outlines, aliases and corridor routes live in
`frontend/src/lib/map/shaLevel3.ts`, not in the API: they are static, public building
information. Resolution and routing run in the browser from the `location` field.
See [map-verification.md](map-verification.md).
