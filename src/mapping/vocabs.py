"""Per-source value vocabularies (`SETU-0031`, `§11.3`, `H6`).

Versioned beside the mappings so a new policy status is a table change, not a
guess. Three columns named "status", three vocabularies, no shared meaning
(`H13`): an `insurance` letter is not a `theft` recovery word, and neither is a
`morth` case state. Looking a value up in the wrong table is the false-friend
bug the matcher is built to reject.

An unmapped key is an error. Passing it through would let a status the system
has not been taught become a wrongful penalty.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

VOCAB_VERSION: Final[str] = "vocabs-1"

# (source_id, relation, attribute) → source-token → canonical token
TABLES: Final[Mapping[tuple[str, str, str], Mapping[str, str]]] = {
    ("insurance", "policy", "pol_status"): {
        "A": "ACTIVE",
        "L": "LAPSED",
        "C": "CANCELLED",
        "X": "EXPIRED",
    },
    ("theft", "theft_report", "recovery_status"): {
        "NOT_RECOVERED": "OPEN",
        "RECOVERED": "CLOSED",
        "PARTIAL": "OPEN",
    },
    ("morth", "enforcement_case", "status"): {
        "OPEN": "OPEN",
        "UNDER_REVIEW": "OPEN",
        "CLOSED": "CLOSED",
    },
}

STATUS_DEFAULTS: Final[Mapping[str, tuple[str, str]]] = {
    "insurance": ("policy", "pol_status"),
    "theft": ("theft_report", "recovery_status"),
    "morth": ("enforcement_case", "status"),
}


def table_for(source_id: str, relation: str, attribute: str) -> Mapping[str, str] | None:
    """The lookup for this source attribute, or `None` if it has no vocabulary."""
    return TABLES.get((source_id, relation, attribute))
