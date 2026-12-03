"""Classify the locations in a schedule against the map's known locations (Phase 6).

Used only for STAFF validation reports ("which rooms will the kiosk be unable to show?").
It mirrors frontend/src/lib/map/resolve.ts exactly:

    candidates = ["<area> <room>", "<area>"] (normalised), first alias found decides:
        verified alias   -> "mapped"      the kiosk will highlight it
        unverified alias -> "unverified"  the kiosk shows the staff message
        no alias at all  -> "unknown"     the kiosk shows the staff message
    no location          -> "missing"

The alias list is shared/known-locations.json, which a frontend test keeps identical to
the map data, so backend reports and kiosk behaviour cannot disagree.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from app.config import PROJECT_ROOT
from app.schedule.models import ExamLocation, ParsedSchedule

logger = logging.getLogger(__name__)

KNOWN_LOCATIONS_FILE = PROJECT_ROOT / "shared" / "known-locations.json"
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")
_LETTER_THEN_DIGIT = re.compile(r"(?<=[A-Z])(?=[0-9])")


class MapStatus(StrEnum):
    MAPPED = "mapped"
    UNVERIFIED = "unverified"
    UNKNOWN = "unknown"
    MISSING = "missing"
    UNCHECKED = "unchecked"  # the alias file could not be read


def normalize_alias(text: str) -> str:
    """Same rule as the frontend: upper case, letters and digits, single spaces, and a
    space between letters and a following number ("sha356" -> "SHA 356")."""
    spaced = _LETTER_THEN_DIGIT.sub(" ", _NON_ALNUM.sub(" ", text.upper()))
    return " ".join(spaced.split())


def load_aliases(path: Path = KNOWN_LOCATIONS_FILE) -> Mapping[str, bool] | None:
    """normalised alias -> verified. None if the file is missing or malformed."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {normalize_alias(str(a["text"])): bool(a["verified"]) for a in raw["aliases"]}
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Known-locations file unavailable; location checks skipped")
        return None


@dataclass(frozen=True, slots=True)
class CanonicalTable:
    """normalised alias -> (place id, verified), and place id -> official display name."""

    aliases: Mapping[str, tuple[str, bool]]
    names: Mapping[str, str]


def load_canonical_table(path: Path = KNOWN_LOCATIONS_FILE) -> CanonicalTable | None:
    """None if the file is missing or malformed (then locations are only whitespace-cleaned)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        aliases = {
            normalize_alias(str(a["text"])): (str(a["placeId"]), bool(a["verified"]))
            for a in raw["aliases"]
        }
        names = {str(k): str(v) for k, v in raw["places"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Known-locations file unavailable; room names are not canonicalised")
        return None
    return CanonicalTable(aliases=aliases, names=names)


@lru_cache(maxsize=1)
def default_canonical_table() -> CanonicalTable | None:
    """The shared table, read once per process (the map changes only with a release)."""
    return load_canonical_table()


def canonical_location(
    location: ExamLocation | None, table: CanonicalTable | None
) -> ExamLocation | None:
    """Deterministic room-name cleaning (Phase 7A data-cleaning step 4).

    A VERIFIED alias becomes the place's official name, whatever its spelling or case:
        "test center", "TEST CENTRE", "SHA 344"  -> "Test Centre"
        "sas", "SAS hallway"                     -> "SAS Hallway"
        "sha356", "SHA  356"                     -> "SHA 356"
    Anything else (unknown, unverified) is kept exactly as staff wrote it (already
    whitespace-cleaned), e.g. "U Class": never guessed, never mapped to a nearby room.
    The room reference ("Room 14") is always kept.
    """
    if location is None or table is None:
        return location
    match = table.aliases.get(normalize_alias(location.area))
    if match is None or not match[1] or match[0] not in table.names:
        return location
    return ExamLocation(area=table.names[match[0]], room=location.room)


def classify(location: ExamLocation | None, aliases: Mapping[str, bool] | None) -> MapStatus:
    if location is None:
        return MapStatus.MISSING
    if aliases is None:
        return MapStatus.UNCHECKED
    candidates = [normalize_alias(f"{location.area} {location.room}")] if location.room else []
    candidates.append(normalize_alias(location.area))
    for candidate in candidates:
        if candidate in aliases:
            return MapStatus.MAPPED if aliases[candidate] else MapStatus.UNVERIFIED
    return MapStatus.UNKNOWN


@dataclass(frozen=True, slots=True)
class LocationUsage:
    """One distinct location label and how many exam entries use it (no student data)."""

    label: str  # e.g. "SAS - Room 345"; "(missing)" when blank
    exams: int
    status: MapStatus


def location_report(
    parsed: ParsedSchedule, aliases: Mapping[str, bool] | None
) -> tuple[LocationUsage, ...]:
    counts: Counter[tuple[str, MapStatus]] = Counter()
    for record in parsed.index.values():
        for assignment in record.assignments:
            location = assignment.location
            label = location.label if location else "(missing)"
            counts[(label, classify(location, aliases))] += 1
    return tuple(
        LocationUsage(label=label, exams=n, status=status)
        for (label, status), n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )
