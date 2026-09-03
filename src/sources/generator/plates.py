"""Plate grouping, per-source spelling (`§4.6`), and OCR confusions (`H12`).

`canon_vrn` (D-005) is compact uppercase. This module renders that form into each
source's own spelling and, separately, applies OCR-plausible substitutions. The two
are not mixed: a format function never repairs a damaged plate.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from random import Random

from .catalog import RESERVED_PATTERN, RESERVED_STATE

RESERVED_PLATE = re.compile(RESERVED_PATTERN)

# Bidirectional, OCR-plausible only (`§12.1`, `H12`). Z↔2 is in the design even
# though the reserved state is ZZ: we never substitute the leading state letters.
OCR_CONFUSIONS: dict[str, str] = {
    "O": "0",
    "0": "O",
    "I": "1",
    "1": "I",
    "S": "5",
    "5": "S",
    "B": "8",
    "8": "B",
    "Z": "2",
    "2": "Z",
}

_STATE_END = 2  # first two characters are the state code; never OCR-corrupt them


class Plate:
    """One registration number in the reserved test block."""

    def __init__(self, canon: str) -> None:
        if not RESERVED_PLATE.fullmatch(canon):
            msg = f"plate {canon!r} is outside the reserved test block {RESERVED_PATTERN}"
            raise ValueError(msg)
        self.canon = canon

    @property
    def state(self) -> str:
        return self.canon[:2]

    @property
    def rto(self) -> str:
        return self.canon[2:4]

    @property
    def series(self) -> str:
        return self.canon[4:6]

    @property
    def number(self) -> str:
        return self.canon[6:10]

    @property
    def spaced(self) -> str:
        """`anpr` — `ZZ 0A AA 0001`."""
        return f"{self.state} {self.rto} {self.series} {self.number}"

    @property
    def hyphenated(self) -> str:
        """`rto` — `ZZ-0A-AA-0001`."""
        return f"{self.state}-{self.rto}-{self.series}-{self.number}"

    @property
    def compact(self) -> str:
        """`insurance` and `morth` — `ZZ0AAA0001`. Also the canonical form."""
        return self.canon

    @property
    def lower(self) -> str:
        """`theft` — `zz0aaa0001`."""
        return self.canon.lower()

    def confusable_indices(self, spaced: str | None = None) -> list[int]:
        text = self.spaced if spaced is None else spaced
        return [
            i
            for i, char in enumerate(text)
            if char in OCR_CONFUSIONS and i >= _STATE_END
        ]

    def corrupt(self, rng: Random, substitutions: int = 1) -> str:
        """Return a spaced `anpr` string after `substitutions` OCR swaps.

        The leading state code is never touched, so `§12.1` blocking on state
        still sees `ZZ`. Each swap is one of the five published pairs.
        """
        chars = list(self.spaced)
        idxs = self.confusable_indices(self.spaced)
        if len(idxs) < substitutions:
            msg = f"{self.canon} has {len(idxs)} confusable chars, need {substitutions}"
            raise ValueError(msg)
        for i in rng.sample(idxs, substitutions):
            chars[i] = OCR_CONFUSIONS[chars[i]]
        return "".join(chars)


def iter_reserved_plates() -> Iterator[str]:
    """Yield every plate in the reserved block, RTO then series then number."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    digits = "0123456789"
    for rto_d in digits:
        for rto_l in letters:
            for s1 in letters:
                for s2 in letters:
                    for num in range(1, 10000):
                        yield f"{RESERVED_STATE}{rto_d}{rto_l}{s1}{s2}{num:04d}"
