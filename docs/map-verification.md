# Floor Map Verification Checklist (SHA Level 3)

The kiosk draws **orange walking arrows only for routes staff have confirmed on site**.
Everything below was measured from the supplied map image (`Shaw 3rd Floor Map.png`);
the image shows rooms and corridors but **no doors**, so each item needs a walk-through.

Data file: `frontend/src/lib/map/shaLevel3.ts` (image-pixel coordinates, 1412 x 1114).

## How to verify and enable a route

1. Build a **staff review** copy of the kiosk (never for students):
   `cd frontend && NEXT_PUBLIC_MAP_REVIEW_MODE=true npm run build`
   Dashed grey draft routes appear for every highlightable room.
2. Walk each draft route from the kiosk's "here" marker. Confirm the corridor is
   walkable and find the room's actual door.
3. In `shaLevel3.ts`, for each confirmed item set `verified: true` (and
   `stepFree: true` only if there are no steps, stairs or other barriers).
   If a door is elsewhere, change the approach node (or add a node) first.
4. Rebuild normally (`npm run build`) and run `npm test`: the data-integrity and
   wall-avoidance tests must still pass.
5. Record who verified what, and when, in the log below.

## Status (2026-11-23)

| Item | Status |
|---|---|
| Room outlines (all rooms printed on the map) | Measured from the map; used for highlighting |
| "here" marker position = kiosk position | **Confirm the kiosk is installed at the printed marker** |
| Corridor edges (main corridor, east walkway, west walkway, SAS hallway) | ⏳ unverified |
| Door / approach for SHA 356, 358, 360, 362 (north side of main corridor) | ⏳ unverified |
| Door / approach for SHA 357, 359, 361 (south side of main corridor) | ⏳ unverified |
| Test Centre (SHA 344) entrance: printed "Entrance to test center" arrow | ⏳ unverified |
| SHA 341 approach from the east walkway | ⏳ unverified |
| SAS-hallway rooms (313-339, 315-345) reached via the west walkway | ⏳ unverified; confirm the west walkway connects |
| SHA 350-354 | No walkway drawn beside them: highlight only, no route possible |
| Printer room | Not a destination (no alias) |
| Light-blue shaded regions | Purpose unknown; routes never pass through them |
| Step-free access on every edge | ⏳ unverified (stair icons are stairwells; floor access not confirmed) |

## Aliases needing confirmation

| Spreadsheet wording | Proposed place | Status |
|---|---|---|
| `SAS` + `Room 345` | SHA 345 | ⏳ unverified: not used until confirmed |
| `SAS` (no room) | ? | Unknown: staff message |
| `U Class` (+ room) | ? | Unknown: staff message |
| `Test Center` + `Room N` | SHA 344 (Test Centre area) | Uses the printed "Test centre" label |

## Verification log

| Date | Verified by | Items | Notes |
|---|---|---|---|
| | | | |
