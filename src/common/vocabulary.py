"""Closed vocabularies the whole contract is written in.

Each of these is an enum rather than a string because every one of them is something the
mediator branches on, and a typo in a branch key is a silent wrong answer rather than a
crash. `§11.3` makes the same argument about *data* values: an unmapped status is an error
surfaced to the operator, never a silent pass-through.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum


class WireFormat(StrEnum):
    """`D-003` — three wire formats across five wrappers.

    The formats differ so that the wrapper layer does something visible: rubric item 7 is
    "establishing the communication between the data sources", and five identical JSON
    calls would demonstrate nothing about it.
    """

    JSON = "JSON"
    XML = "XML"
    CSV = "CSV"


class StorageEngine(StrEnum):
    """What is actually behind a wrapper (`§4`).

    Four technologies across five isolated stores (`D-016`). The count is deliberately not
    five: the isolation is what the assignment asks for, and claiming a fifth engine would
    be padding. The mediator never reads this to decide how to *talk* to a source — that is
    the wrapper's whole job (`§10.4`) — but `/health` reports it so `bin/check` can assert
    each wrapper still owns the store it is supposed to own.
    """

    SQLITE = "SQLITE"
    MARIADB = "MARIADB"
    POSTGRESQL = "POSTGRESQL"
    FILESYSTEM_JSON = "FILESYSTEM_JSON"


class AttributeType(StrEnum):
    """Declared type of a source attribute.

    `theft` emits untyped CSV (`H9`), so coercion is driven by what the descriptor declares
    rather than by what the wire happens to carry (`§11.4`). That makes this enum the input
    to type coercion, not a comment about it.
    """

    STRING = "STRING"
    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    FLOAT = "FLOAT"
    BOOLEAN = "BOOLEAN"
    DATE = "DATE"
    TIMESTAMP = "TIMESTAMP"


class DateFormat(StrEnum):
    """`H3`, `§11.2` — the date spellings that exist across the five sources.

    Declared per attribute and **never inferred**. `03-09-2026` and `09-03-2026` are both
    valid dates in different formats and mean different days; a guess here is a wrong
    enforcement date on a real citizen's record. Parsing lives in `§11` (`SETU-0031`);
    this enum only lets a source say which one it means.
    """

    ISO_DATE = "ISO_DATE"
    """``YYYY-MM-DD`` — a native ``DATE`` column, e.g. `rto`.``registered_on``."""

    ISO_TIMESTAMP_UTC = "ISO_TIMESTAMP_UTC"
    """``YYYY-MM-DDTHH:MM:SSZ`` — e.g. `anpr`.``captured_at``."""

    DMY_DASH = "DMY_DASH"
    """``DD-MM-YYYY`` — `insurance`, deliberately stored as text rather than a DATE."""

    YMD_SLASH = "YMD_SLASH"
    """``YYYY/MM/DD`` — `theft`."""

    DMY_SLASH = "DMY_SLASH"
    """``DD/MM/YYYY`` — `morth`. Same field order as ``DMY_DASH``, different separator."""


DATE_FORMAT_PATTERN: Mapping[DateFormat, str] = {
    DateFormat.ISO_DATE: "%Y-%m-%d",
    DateFormat.ISO_TIMESTAMP_UTC: "%Y-%m-%dT%H:%M:%SZ",
    DateFormat.DMY_DASH: "%d-%m-%Y",
    DateFormat.YMD_SLASH: "%Y/%m/%d",
    DateFormat.DMY_SLASH: "%d/%m/%Y",
}
"""The strptime pattern each declared format means.

Kept beside the enum, and covered by a test that every member appears here, so that adding
a sixth date format cannot leave `§11.2` guessing what it parses with.
"""


class PlateFormat(StrEnum):
    """`§4.6` — how a source spells the shared key's *value*.

    Five sources, one shared attribute, five names for it and four spellings of its value.
    The descriptor declares which spelling this source uses so `§10.2` can invert a
    canonical predicate back into the source's own literal and push it down. Without that
    the mediator would have to fetch whole relations and filter locally, which is
    federation abandoned at the first difficulty.

    Rendering canonical to source form is `§11.1`'s job, not this module's.
    """

    SPACED_UPPER = "SPACED_UPPER"
    """Uppercase, groups separated by single spaces — `anpr`."""

    COMPACT_UPPER = "COMPACT_UPPER"
    """Uppercase, no separators — `insurance` and `morth`. Also the canonical form."""

    HYPHENATED_UPPER = "HYPHENATED_UPPER"
    """Uppercase, groups separated by hyphens — `rto`."""

    COMPACT_LOWER = "COMPACT_LOWER"
    """Lowercase, no separators — `theft`."""
