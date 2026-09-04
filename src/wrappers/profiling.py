"""Compute an :class:`AttributeProfile` from values (`SETU-0013`.., `§4.7`, `C§4.5`).

Pure functions. Nothing here opens a store, reads settings or knows which source it is
working for — each wrapper reads its own database and hands the values in. That is what
lets all five share this code while each still opens only the store it owns.

Shared on purpose. Five wrappers each writing their own histogram is five chances for
`Isim` (`C§4.5`) to be comparing distributions computed slightly differently — one
counting nulls in the length histogram, one not — and a similarity score built from two
incompatible summaries is wrong in a way that looks like a tuning problem.

The sample is bounded by the contract (`MAX_SAMPLE_VALUES`) and it is taken
**deterministically**: the first N distinct values in sorted order, not a random draw.
A profile that changes when nothing changed makes `§16.3` drift detection useless, and
makes the matcher's own test suite flaky for reasons nobody would find quickly.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from common.profile import (
    MAX_SAMPLE_VALUES,
    AlphabetComposition,
    AttributeProfile,
    ProfileScalar,
    SourceProfile,
)

EMPTY_ALPHABET = AlphabetComposition(
    digits=0.0, letters_upper=0.0, letters_lower=0.0, whitespace=0.0, other=0.0
)


def alphabet_of(values: Iterable[ProfileScalar]) -> AlphabetComposition:
    """Character composition across non-null values, as fractions summing to 1.

    Booleans and numbers are rendered the way the source would render them, because that
    is what the matcher is comparing: `theft` emits everything as text (`H9`), so a
    column of integers there and a column of integers in `rto` should profile alike.
    """
    digits = upper = lower = space = other = 0
    for value in values:
        for char in _render(value):
            if char.isdigit():
                digits += 1
            elif char.isupper():
                upper += 1
            elif char.islower():
                lower += 1
            elif char.isspace():
                space += 1
            else:
                other += 1
    total = digits + upper + lower + space + other
    if total == 0:
        return EMPTY_ALPHABET
    return AlphabetComposition(
        digits=digits / total,
        letters_upper=upper / total,
        letters_lower=lower / total,
        whitespace=space / total,
        other=other / total,
    )


def length_histogram(values: Iterable[ProfileScalar]) -> dict[int, int]:
    """Value length to count, over non-null values only.

    Non-null only because the contract checks that the histogram covers exactly the
    non-null values: a histogram that also counted nulls as length 0 would describe a
    column that does not exist, and `Isim` would compare it as though it did.
    """
    histogram: dict[int, int] = {}
    for value in values:
        length = len(_render(value))
        histogram[length] = histogram.get(length, 0) + 1
    return histogram


def profile_attribute(
    relation: str,
    attribute: str,
    values: Sequence[ProfileScalar | None],
) -> AttributeProfile:
    """One column's summary. ``values`` is every value in the column, nulls included."""
    present = [value for value in values if value is not None]
    distinct = _distinct(present)
    return AttributeProfile(
        relation=relation,
        attribute=attribute,
        row_count=len(values),
        null_count=len(values) - len(present),
        distinct_count=len(distinct),
        min_value=_bound(present, low=True),
        max_value=_bound(present, low=False),
        length_histogram=length_histogram(present),
        alphabet=alphabet_of(present),
        sample_values=tuple(distinct[:MAX_SAMPLE_VALUES]),
    )


def source_profile(
    source_id: str,
    schema_version: str,
    generated_at: datetime,
    attributes: Sequence[AttributeProfile],
) -> SourceProfile:
    return SourceProfile(
        source_id=source_id,
        schema_version=schema_version,
        generated_at=generated_at,
        attributes=tuple(attributes),
    )


def _render(value: ProfileScalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _distinct(values: Sequence[ProfileScalar]) -> list[ProfileScalar]:
    """Distinct values in a stable order, so the sample is reproducible.

    Sorted by rendered text rather than by native value: a column can mix an int and a
    string once it has been through CSV (`H9`), and comparing those directly raises.
    """
    return sorted(set(values), key=_render)


def _bound(values: Sequence[ProfileScalar], *, low: bool) -> ProfileScalar | None:
    """Min or max, compared natively when the column is numeric and as text otherwise.

    `Isim` compares numeric ranges (`common.profile`), so a numeric column must report
    numeric bounds — ``max("9", "10")`` is ``"9"`` as text and 10 as a number, and the
    text answer would make a range comparison nonsense.
    """
    if not values:
        return None
    numeric = [v for v in values if isinstance(v, int | float) and not isinstance(v, bool)]
    if len(numeric) == len(values):
        return min(numeric) if low else max(numeric)
    rendered = [_render(v) for v in values]
    return min(rendered) if low else max(rendered)
