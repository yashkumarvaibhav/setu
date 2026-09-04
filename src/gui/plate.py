"""Plate spelling for the search field (`SETU-0039`, `§11.1`, `§4.6`, `D-005`).

The GUI cannot import the mediator (`ARCHITECTURE.md`), so this module holds the
same total function: strip non-alphanumerics, uppercase, no OCR repair. A test
pins it against `mediator.normalize.canon_vrn`.

Well-formedness is the `§4.6` grouping the design example and the reserved
corpus share: two letters, one digit, three letters, four digits. `NOTAPLATE`
normalises but is not a plate, and that distinction is the malformed state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

WELL_FORMED = re.compile(r"^[A-Z]{2}[0-9][A-Z]{3}[0-9]{4}$")

MALFORMED_MESSAGE = (
    "A plate looks like DL8CAB1234 — two letters, an RTO code, a series and "
    "four digits. Spaces and hyphens are fine. This is not a missing vehicle."
)


def canon_vrn(value: object) -> str:
    """`D-005`, `§11.1`: strip non-alphanumerics, uppercase. No fuzzy correction."""
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


@dataclass(frozen=True)
class ParsedPlate:
    raw: str
    canonical: str
    well_formed: bool


def parse_plate(raw: str) -> ParsedPlate:
    canonical = canon_vrn(raw)
    return ParsedPlate(
        raw=raw,
        canonical=canonical,
        well_formed=WELL_FORMED.fullmatch(canonical) is not None,
    )
