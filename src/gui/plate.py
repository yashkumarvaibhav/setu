"""Plate spelling for the search field (`SETU-0039`, `§11.1`, `§4.6`, `D-005`).

The GUI cannot import the mediator (`ARCHITECTURE.md`), so this module holds the
same total function: strip non-alphanumerics, uppercase, no OCR repair. A test
pins it against `mediator.normalize.canon_vrn`.

Well-formedness accepts common state and Bharat-series shapes (D-076), including
the `§4.6` example. `NOTAPLATE` normalises but is not a plate, and that distinction
is the malformed state. This is a shape check, not proof of a registration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

WELL_FORMED = re.compile(r"^(?:[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}|[0-9]{2}BH[0-9]{4}[A-Z]{1,2})$")

# `§6.4`, D-049: every stored plate comes from this reserved state code, which no real
# registration uses. The GUI cannot import the generator, so a test pins this copy to
# `sources.generator.catalog.RESERVED_STATE`.
RESERVED_STATE = "ZZ"

MALFORMED_MESSAGE = (
    "A state plate has two letters, one or two digits, one to three letters and four digits "
    "(MH12A1234, UP16ABC1234, DL8CAB1234 or RJ14CV0002). A Bharat-series plate has two "
    "digits, BH, four digits and one or two letters (22BH1234AB). Spaces and hyphens are "
    "fine. This is not a missing vehicle."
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
