"""`GET /query` and `GET /candidates` — the bounded surface the mediator may call (`§10.4`).

Wrappers accept **predicates, not SQL**. The mediator cannot ask `theft` for an arbitrary
join; it asks for a relation and a small set of restrictions, and each wrapper translates
that into its own dialect — SQL in three dialects for three engines, a document scan for
`morth`, a CSV filter for `theft`. The mediator holds no dialect knowledge, which is exactly
what lets `§4.7` claim engine independence and `D-009` keep the mediator free of database
credentials.

The vocabulary is deliberately small: equality, membership and range. Every predicate a
wrapper accepts is one it can push into an index; there is no operator here that could turn
into a scan of a source the mediator chose to walk. That bound is why `D-012` had to add a
separate ``/candidates`` operation rather than a ``LIKE`` — a prefix predicate in the general
vocabulary would have let any query scan any source, which is the thing this module exists
to prevent.

There is no field anywhere in this module that carries SQL, and :class:`ContractModel`
forbids extra fields, so a request that tried to smuggle one is a parse error at the
boundary rather than a convention.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from common.model import ContractModel, Identifier

MAX_IN_VALUES = 100
"""Cap on a membership predicate.

`§10.3` fans out on a resolved identity, and an unbounded ``IN`` list is a full scan with
extra steps — the same bound `§10.4` puts on everything else in this vocabulary.
"""

type Cell = str | int | float | bool | None
"""One value as the source rendered it.

Untyped on purpose at this layer: `theft` emits CSV where everything is text (`H9`), and
`§11.4` coerces against the descriptor's declared types rather than against whatever the wire
happened to carry. A wrapper that guessed a type here would be normalizing without recording
that it had, and `§15` would then describe a value nobody produced.
"""

type PredicateValue = str | int | float | bool
"""A predicate literal. ``None`` is not one: SQL's ``= NULL`` is not a restriction, and a
wrapper translating it would produce an empty result that looks exactly like a source that
holds nothing — `§14.2` again, by a quieter route."""


class PredicateOp(StrEnum):
    """The whole vocabulary. Adding to it is a `§10.4` decision, not a convenience."""

    EQ = "EQ"
    IN = "IN"
    RANGE = "RANGE"


class EqualityPredicate(ContractModel):
    """``attribute = value``. The common case — `§10.2` inverts the canonical plate into
    each source's own literal and pushes exactly this down."""

    op: Literal[PredicateOp.EQ] = PredicateOp.EQ
    attribute: Identifier
    value: PredicateValue


class MembershipPredicate(ContractModel):
    """``attribute IN (...)``, bounded by :data:`MAX_IN_VALUES`."""

    op: Literal[PredicateOp.IN] = PredicateOp.IN
    attribute: Identifier
    values: tuple[PredicateValue, ...] = Field(min_length=1, max_length=MAX_IN_VALUES)


class RangePredicate(ContractModel):
    """``lower ≤ attribute ≤ upper``, either bound optional.

    `Q2` — uninsured vehicles sighted in a window — is a date range pushed into `anpr`
    (`§10.5`). Bounds are compared by the source in its own storage order, so a date range is
    expressed in the spelling that source uses (`§11.2`); the mediator converts on the way
    down, as it does for the plate.
    """

    op: Literal[PredicateOp.RANGE] = PredicateOp.RANGE
    attribute: Identifier
    lower: PredicateValue | None = None
    upper: PredicateValue | None = None
    include_lower: bool = True
    include_upper: bool = True

    @model_validator(mode="after")
    def _a_range_has_at_least_one_bound(self) -> Self:
        if self.lower is None and self.upper is None:
            raise ValueError(
                f"{self.attribute}: an unbounded range is not a restriction — it asks the "
                f"source for everything it has (§10.4)"
            )
        return self


type Predicate = Annotated[
    EqualityPredicate | MembershipPredicate | RangePredicate,
    Field(discriminator="op"),
]


class QueryRequest(ContractModel):
    """One relation, restricted. Conjunctive: every predicate must hold.

    No disjunction, no joins, no ordering, no SQL. A wrapper serves its own source and
    nothing else (`§4.7`), so a join across sources has nowhere to happen but the mediator,
    which is `§10.3`'s job and is visible in the trace when it does.
    """

    relation: Identifier
    predicates: tuple[Predicate, ...] = ()

    @model_validator(mode="after")
    def _one_restriction_per_attribute(self) -> Self:
        """Two restrictions on one column are either redundant or contradictory, and a
        contradiction returns nothing — which arrives at the GUI looking like a source that
        holds nothing (`§14.2`). A range carries both of its bounds, so nothing legitimate
        needs two."""
        attributes = [p.attribute for p in self.predicates]
        if len(set(attributes)) != len(attributes):
            raise ValueError(f"{self.relation}: more than one predicate on the same attribute")
        return self


class QueryResponse(ContractModel):
    """What the source answered — never whether it answered.

    That distinction lives one level up, in :mod:`common.result`: this model is the payload
    of an ``ANSWERED``, and a source that did not answer produces no ``QueryResponse`` at all
    rather than an empty one (`§14.2`).
    """

    relation: Identifier
    rows: tuple[dict[str, Cell], ...] = ()
    matched_row_count: int = Field(ge=0)
    """How many rows the source found, which is not always how many it returned."""

    truncated: bool = False
    """Set when the wrapper capped the result.

    Completeness is evidence (`C§1.3`, `§16.2`): a partial answer that says it is partial is
    usable, and a partial answer that presents itself as complete is worse than no answer.
    """

    @model_validator(mode="after")
    def _truncation_is_reported_honestly(self) -> Self:
        returned = len(self.rows)
        if returned > self.matched_row_count:
            raise ValueError(
                f"{self.relation}: returned {returned} rows but claims {self.matched_row_count} "
                f"matched"
            )
        if self.truncated and returned == self.matched_row_count:
            raise ValueError(f"{self.relation}: marked truncated but returned every matched row")
        if not self.truncated and returned != self.matched_row_count:
            raise ValueError(
                f"{self.relation}: returned {returned} of {self.matched_row_count} matched rows "
                f"without marking the result truncated"
            )
        return self


class CandidateRequest(ContractModel):
    """`D-012`, `§12.1` stage 1 — blocking for an OCR-damaged plate.

    An exact predicate cannot retrieve a damaged plate: `§10.2` inverts it into five exact
    literals and none of them match, so the vehicle presents as five sources answering
    "nothing found" when in fact nobody was ever asked the right question. This operation is
    the right question, and it is bounded so that it cannot become the scan `§10.4` forbids.

    The caller sends what it can see on a damaged read — how long the plate is, and the state
    code it starts with — and nothing else.
    """

    plate_length: int = Field(ge=1, le=32)
    """Length of the **canonical** form (`canon_vrn`, `D-005`), not of the caller's or the
    source's spelling (`D-025`).

    The damaged read is spaced (13 characters), `rto` stores hyphenated (13) and the
    canonical form is compact (10). Undefined, this integer means three things, and
    `§12.1` step 2 then measures edit distance between a spaced string and a hyphenated
    one, where every separator counts as an edit. Each wrapper converts to its own
    spelling; its descriptor declares that spelling, so it can.
    """

    state_code: str = Field(pattern=r"^[A-Z]{2}$")
    """The leading state code, e.g. the two letters an Indian registration mark opens with.

    Note that this block is not selective against this project's corpus: `§6.4` draws every
    plate from one reserved state, so (length, state) selects nearly the whole registry
    (`D-025`). A caller must not read `truncated=false` as evidence that the block narrowed
    anything.
    """


class CandidateResponse(ContractModel):
    """At most ``k`` identity values, **and nothing else** (`§4.7`).

    Not rows. A blocking operation that returned records would be a way to read a source
    without going through `/query`, and the resolver does not need them: `§12.1` ranks
    candidates by confusion-aware distance on the identity string itself, then fans out on
    the *resolved* plate through the ordinary path.
    """

    candidates: tuple[str, ...] = ()
    """Identity values in this source's own spelling (`§4.6`); the caller knows which from
    the descriptor."""

    k_cap: int = Field(ge=1)
    """The wrapper's own cap, reported so the caller can see the bound it was held to.

    Capped by the wrapper and never by the caller (`D-012`) — a caller-supplied ``k`` would
    make the bound a request rather than a guarantee, and the guarantee is the point.
    """

    truncated: bool = False
    """More candidates matched the block than the cap allowed.

    `§12.1` treats a truncated candidate set as `AMBIGUOUS` rather than picking from it: the
    best match may be one of the ones that did not fit. `AMBIGUOUS` never auto-resolves and
    never triggers enforcement.
    """

    @model_validator(mode="after")
    def _the_cap_is_respected_and_the_candidates_are_distinct(self) -> Self:
        if len(self.candidates) > self.k_cap:
            raise ValueError(
                f"returned {len(self.candidates)} candidates against a cap of {self.k_cap}"
            )
        if len(set(self.candidates)) != len(self.candidates):
            raise ValueError("duplicate candidate — a repeat spends the bound without adding one")
        return self
