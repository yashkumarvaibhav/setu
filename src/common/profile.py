"""`GET /profile` — instance evidence about a source, without the instances (`§4.7`).

`C§4.4`: a strong matcher uses names, structure, instances, constraints and context.
:mod:`common.descriptor` carries the names, structure and constraints; this carries the
instances — as summaries.

Summaries rather than rows is the whole point. `Isim` (`C§4.5`'s instance-based signal) needs
a distribution, not a table, and a mediator that pulled bulk data to compare two columns
would be a warehouse with extra steps. `§4.7` says it plainly: the matcher never pulls bulk
data. So every field here is bounded by construction, and the value sample has a hard cap
that the model enforces rather than trusts.

`C§3.3` places profiling before integration for the other reason: it is how the data problems
that `§5` designs in — null-heavy columns, value variations, format inconsistencies — become
visible at all.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Self

from pydantic import Field, model_validator

from common.model import ContractModel

MAX_SAMPLE_VALUES = 50
"""Hard cap on the value sample per attribute.

A cap is what makes "the matcher never pulls bulk data" a fact rather than an intention. It
is enforced here, at the contract, so a wrapper cannot decide locally that a slightly bigger
sample would be more accurate — that decision would arrive as a slow, quiet regression in a
component nobody was looking at.
"""

type ProfileScalar = str | int | float | bool
"""A profiled value as the source rendered it.

Kept as a union rather than forced to text because `Isim` compares numeric ranges too, and a
number stringified in the profile and re-parsed by the matcher is a coercion nobody declared.
`theft` renders everything as text anyway (`H9`), which is exactly the case `§11.4` coerces
against the declared type.
"""


class AlphabetComposition(ContractModel):
    """What the characters of a column's values are made of.

    Cheap, bounded, and surprisingly discriminating: a registration mark, a policy number and
    a chassis number are all short uppercase alphanumeric strings, and the mix of digits to
    letters separates them where names alone do not (`H1` gives the matcher five different
    names for one column, and `H13` gives it three identical names for three different ones).

    Fractions of characters across non-null values. All zero when there is nothing to
    profile; otherwise they sum to 1.
    """

    digits: float = Field(ge=0.0, le=1.0)
    letters_upper: float = Field(ge=0.0, le=1.0)
    letters_lower: float = Field(ge=0.0, le=1.0)
    whitespace: float = Field(ge=0.0, le=1.0)
    other: float = Field(ge=0.0, le=1.0)
    """Punctuation and separators — the hyphens and spaces that make `§4.6`'s four spellings
    of one plate look different to an instance matcher until `§11` runs."""

    @model_validator(mode="after")
    def _fractions_are_a_distribution(self) -> Self:
        total = self.digits + self.letters_upper + self.letters_lower + self.whitespace
        total += self.other
        if total == 0.0:
            return self
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"alphabet fractions sum to {total}, not 1.0")
        return self


class AttributeProfile(ContractModel):
    """One column, summarised."""

    relation: str = Field(min_length=1, max_length=128)
    attribute: str = Field(min_length=1, max_length=128)

    row_count: int = Field(ge=0)
    null_count: int = Field(ge=0)
    """Counted, not rated.

    `§4.7` asks for a null *rate*, and :attr:`null_rate` computes it. The wire carries the
    counts because they are exact: two sources with rates of 0.33 and 0.333 may be reporting
    1-in-3 and 1-in-3, or 100-in-300 and 1-in-3, and `Isim` weights those differently.
    """

    distinct_count: int = Field(ge=0)
    """Cardinality over non-null values — `C§4.4`'s key evidence. A column whose distinct
    count equals its non-null count is a candidate key whether or not anyone declared it."""

    min_value: ProfileScalar | None = None
    max_value: ProfileScalar | None = None
    length_histogram: Mapping[int, int] = Field(default_factory=dict)
    """Value length to the number of values with it.

    The distribution `Isim` compares (`C§4.5`). It is also how `§4.6`'s spellings show up
    without any value leaving the source: one plate column is consistently 13 characters,
    another consistently 10.
    """

    alphabet: AlphabetComposition
    sample_values: tuple[ProfileScalar, ...] = Field(default=(), max_length=MAX_SAMPLE_VALUES)

    @property
    def non_null_count(self) -> int:
        return self.row_count - self.null_count

    @property
    def null_rate(self) -> float:
        """`§4.7`'s null rate. Zero rows is not "no nulls" — it is nothing to report."""
        if self.row_count == 0:
            return 0.0
        return self.null_count / self.row_count

    @model_validator(mode="after")
    def _counts_are_consistent(self) -> Self:
        if self.null_count > self.row_count:
            raise ValueError(
                f"{self.relation}.{self.attribute}: {self.null_count} nulls in "
                f"{self.row_count} rows"
            )
        if self.distinct_count > self.non_null_count:
            raise ValueError(
                f"{self.relation}.{self.attribute}: {self.distinct_count} distinct values "
                f"among {self.non_null_count} non-null ones"
            )
        return self

    @model_validator(mode="after")
    def _the_histogram_describes_every_non_null_value(self) -> Self:
        """A histogram that covers only part of the column is a distribution of something
        other than the column, and `Isim` would compare it as though it were the whole."""
        if not self.length_histogram:
            return self
        counted = sum(self.length_histogram.values())
        if counted != self.non_null_count:
            raise ValueError(
                f"{self.relation}.{self.attribute}: length histogram covers {counted} values, "
                f"but {self.non_null_count} are non-null"
            )
        if any(length < 0 for length in self.length_histogram):
            raise ValueError(f"{self.relation}.{self.attribute}: negative value length")
        return self


class SourceProfile(ContractModel):
    """Everything `GET /profile` returns for one source."""

    source_id: str = Field(min_length=1, max_length=128)
    schema_version: str = Field(min_length=1, max_length=40)
    """The descriptor version this profile was computed against.

    Carried so `§16.3` can tell a stale profile from a changed schema. A profile that no
    longer matches the schema it describes degrades `Isim` silently, which is the worst way
    for a matcher to get worse."""

    generated_at: datetime
    """Computed from the live store, never a constant. `SETU-0013` step 2 says so for the
    same reason: a profile frozen at seed time stops describing the source the moment the
    source changes, and nothing downstream can tell."""

    attributes: tuple[AttributeProfile, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _each_attribute_is_profiled_once(self) -> Self:
        seen = {(a.relation, a.attribute) for a in self.attributes}
        if len(seen) != len(self.attributes):
            raise ValueError(f"{self.source_id}: an attribute is profiled more than once")
        return self
