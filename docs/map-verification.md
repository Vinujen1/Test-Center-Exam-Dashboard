# Floor Map Verification Checklist (SHA Level 3)

The kiosk draws **orange walking arrows only for routes staff have confirmed on site**.
Everything below was measured from the supplied map image (`Shaw 3rd Floor Map.png`, updated
2026-11-24; served as `frontend/public/maps/sha-level-3-v2.png`);
the image shows rooms and corridors but **no doors**, so each item needs a walk-through.

Data file: `frontend/src/lib/map/shaLevel3.ts` (image-pixel coordinates, 1412 x 1114).

## Staff confirmation checklist (2026-11-24; items 2, 3 and 5 confirmed by the project owner, see log)

Walking arrows stay **disabled** until every item on a route is physically verified.
Until then students see their highlighted destination only, never invented directions.

Final scope (2026-11-24): three destination types, no door-to-door navigation.

| Destination | Highlight | Arrows appear when confirmed on site |
|---|---|---|
| SHA classrooms (356-362, 357-361, 341) | The room | Laptop at the "here" marker + the walkways to the hallway point beside the room |
| Test Centre ("Test Center", "Test Centre", "SHA 344") | The Test Centre | Laptop + walkway + **its entrance** |
| SAS Hallway ("SAS", "SAS Hallway"; any SAS room number) | The whole hallway, as one area | Laptop + walkway up the right side + the connection left into the hallway |
| Anything else (e.g. "U Class") | None | Never: staff message |

In `shaLevel3.ts`: `startVerified`, each edge's `verified`, and (Test Centre only) the
`SHA 344` approach's `verified`.

| # | Confirm on site | Why it matters | Kiosk change once confirmed | Answer (name, date) |
|---|---|---|---|---|
| 1 | **SHA 344 is the Test Centre.** The new map prints only "Test Center"; the "SHA 344" number came from the previous official map. | A schedule saying "SHA 344" currently highlights the Test Centre. | Confirmed: none. Not confirmed: set the `SHA 344` alias to `verified: false` (shaLevel3.ts + shared/known-locations.json) so "SHA 344" shows the staff message. | |
| 2 | **Where the Test Centre entrance actually is.** The printed arrow (x 1268-1334, y 512) points west at the printer room's lower edge; the Test Centre's east wall is at x = 1099. | Its approach point (`east-entrance`) is where a future route would end. | Move `east-entrance` (or add a node) to the real door, then mark that approach verified. | |
| 3 | **Where the laptop will stand relative to the printed "here" marker** (tip at image pixel 1254, 768, on the east walkway). | Every route starts at the "here" marker. A laptop elsewhere means the marker, and any arrows, would mislead. | Same place: set `startVerified: true`. Elsewhere: move the `kiosk` node and the printed marker needs re-issuing on the map image. | |
| 4 | **Whether an additional map is needed for SAS rooms.** The new map draws the SAS-hallway rooms but labels none of them. | "SAS" now highlights the SAS Hallway **area** (decision 2026-11-24); individual SAS rooms are still not identifiable. | A labelled map (or a confirmed room list per cell) lets those rooms be added as places with verified aliases. | |
| 5 | **The connection from the right-side walkway to the SAS Hallway.** Project owner confirmed (2026-11-24) the hallway is walkable and the way is "up, then left". On the map, the walkway's top opens west into a white gap (y 290-336), then the only way into the hallway crosses the **pale-blue block** (x 1100-1233, y 57-290), which the map does not label as a walkway. | The SAS route (`east-north` -> `gap-west` -> `sas-connector` -> `sas-1055`) depends on it. | Walk it. If walkable: mark those three edges and the east-walkway edges `verified`, and the `SAS HALLWAY` approach (`sas-1055`, just inside the hallway's east end). If not: report the real connection. | |

## How to verify and enable a route

1. Build a **staff review** copy of the kiosk (never for students):
   `cd frontend && NEXT_PUBLIC_MAP_REVIEW_MODE=true npm run build`
   Dashed grey draft routes appear for every highlightable room (review mode ignores
   `startVerified` and all `verified` flags; the student build never does).
2. Walk each draft route from the kiosk's "here" marker. Confirm the corridor is
   walkable and find the room's actual door.
3. In `shaLevel3.ts`, for each confirmed item set `verified: true` (and
   `stepFree: true` only if there are no steps, stairs or other barriers).
   If a door is elsewhere, change the approach node (or add a node) first.
4. Rebuild normally (`npm run build`) and run `npm test`: the data-integrity and
   wall-avoidance tests must still pass.
5. Record who verified what, and when, in the log below.

## Map image update (2026-11-24)

The manager supplied a new map. Same canvas (1412 x 1114 px), so the coordinate system is
unchanged; every line was re-measured by pixel scanning and the surviving room, wall and
walkway edges are within 2 px of the 2026-11-23 values. A frontend test now reads the
PNG header and fails if the image size ever stops matching the map data.

| Change on the new map | Effect in the kiosk |
|---|---|
| Rooms along the SAS hallway drawn but **no longer labelled** | No longer highlightable; "SHA 313"-"SHA 349" and "SHA 345" now resolve to *unknown* (staff message) |
| SHA 350-354 column **removed** | No longer places; *unknown* |
| "SHA 344 / Test centre" now printed as **"Test Center"** | Still highlighted for "Test Center", "Test Centre" and "SHA 344" (see below) |
| "CORRIDOR" now printed as **"CLASSROOM HALLWAY"** | Graph nodes renamed `classroom-*`; geometry unchanged |
| Entrance arrow measured at y = 512 (old node sat on the text label at y = 484) | `east-entrance` node moved onto the printed arrow |

## Status (2026-11-24)

| Item | Status |
|---|---|
| Room outlines: Test Centre, SHA 341, SHA 356-362, SHA 357-361 (labelled on the map) | Re-measured from the new map; used for highlighting; alignment checked in a browser at every zoom level |
| "here" marker position = laptop position (tip at 1254, 768) | **Confirm where the laptop will stand** (checklist item 3) |
| Edges: classroom hallway, east walkway, west walkway, SAS hallway | ⏳ unverified (graph kept for future use; no arrows) |
| SAS connector: east walkway top -> white gap -> pale-blue block -> SAS hallway (added 2026-11-24) | ⏳ unverified (checklist item 5) |
| "here" marker = laptop position (`startVerified`) | ⏳ unconfirmed (checklist item 3): blocks every route |
| Route line in the east walkway at x = 1244 | Measured to stay clear of the printed "Entrance to test center" text (x >= 1257) and arrow (x >= 1268) |
| Door / approach for SHA 356, 358, 360, 362 (north side of classroom hallway) | ⏳ unverified |
| Door / approach for SHA 357, 359, 361 (south side of classroom hallway) | ⏳ unverified |
| Test Centre door: printed "Entrance to test center" arrow at (1268-1334, 512) points west at the printer room's lower edge; the Test Centre's east wall is at x = 1099 | ⏳ unverified: **confirm where the Test Centre door actually is** |
| SHA 341 approach from the east walkway | ⏳ unverified |
| Rooms along the SAS hallway | Not identifiable on the new map: no highlight, no route |
| SAS Hallway (area, printed "SAS HALLWAY") | Highlighted for "SAS" / "SAS Hallway" (dashed orange outline); route pending items 3 and 5 |
| Printer room | Not a destination (no alias) |
| Light-blue shaded regions | Purpose unknown; routes never pass through them |
| Step-free access on every edge | ⏳ unverified. The student step-free option was **removed** 2026-11-24; no route is ever labelled accessible |

## Aliases needing confirmation

| Spreadsheet wording | Place | Status |
|---|---|---|
| `Test Center` / `Test Centre` (+ any room, e.g. "Room 14") | Test Centre outline | ✅ printed "Test Center" on the new map |
| `SHA 344` | Test Centre outline | ✅ kept: the previous official map printed "SHA 344 / Test centre" in this outline. **Staff: please reconfirm**, since the new map no longer prints the number |
| `SAS`, `SAS Hallway` (+ any room, e.g. "Room 345") | SAS Hallway **area** | ✅ project owner, 2026-11-24. The room number is shown as published but never mapped to a specific room |
| `U Class` (+ room) | ? | Unknown: staff message |
| Former SAS-hallway room numbers (`SHA 313`-`SHA 349`, `SHA 350`-`SHA 354`) | ? | Unknown until a labelled map is supplied |

## Verification log

| Date | Verified by | Items | Notes |
|---|---|---|---|
| 2026-11-24 | Project owner | Laptop at the printed "here" marker (`startVerified`); east walkway; classroom hallway (to SHA 362); Test Centre entrance beside the printed arrow; SAS connection (gap + pale-blue block, which is open floor) to the SAS Hallway | Arrows now shown for SHA 356-362, 357-361, 341, the Test Centre and the SAS Hallway. Still UNVERIFIED (used by no confirmed route): west walkway and the west part of the SAS hallway. Step-free never claimed. |
| | | | |
