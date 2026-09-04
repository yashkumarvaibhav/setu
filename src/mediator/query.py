"""The `§10.1` structured query object — Part C's NLQ seam (`§23`, SETU-0028).

A request entering the mediator is already a query over the seven global relations:
relations, projections, predicates, joins, ordering, limit, and the `:asof` instant.
Part C will parse natural language *into* this object; nothing below `§10.2` changes
when it does. This module is that object, and a parser for the object, and **not** a
natural-language parser (`§22`).

Validation is against the `§7` schema. An unknown relation or attribute is rejected
by name, never silently dropped — a dropped name is a query the operator did not
write, and the trace (`§19.3`) would then describe a different question from the one
that was asked.

`:asof` is required on every query. The default is the corpus instant, not
the wall clock: a clock reading would make `InsuranceCover.cover_status` (`§9.8`)
a function of when the process happened to start, and a replay of the same request
would not be the same query.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self

from pydantic import Field, model_validator

from common.model import ContractModel, Identifier
from common.query import MAX_IN_VALUES, PredicateOp, PredicateValue
from match.global_schema import GLOBAL_ATTRIBUTE_INDEX, GLOBAL_RELATIONS, VRN

DEFAULT_ASOF: Final[date] = date(2026, 9, 3)
"""Corpus 'today'. Copied, not imported, so this package never touches `sources`
(`§4.7`, `D-009`). `tests/mediator/test_query.py` pins it to `catalog.ASOF`."""

SIGHTING_WINDOW_START: Final[date] = date(2026, 7, 6)
"""First day of the `§6.1` 60-day sighting span — Q2's window lower bound.

Equals `DEFAULT_ASOF` minus 59 days. Pinned to `sources.generator.build.WINDOW_START`
by the same test; not imported from there.
"""

# Named plates (`§6.2`). Same isolation: the strings are the published fixtures,
# and the test file is what is allowed to import `sources.generator` to prove it.
Q1_VRN: Final[str] = "ZZ0AAA0001"  # FIXTURE_CLEAN_INSURED
Q4_VRN_A: Final[str] = "ZZ0AAA0012"  # FIXTURE_OWNER_WITH_TWO_VEHICLES
Q4_VRN_B: Final[str] = "ZZ0AAA0013"  # FIXTURE_OWNER_WITH_TWO_VEHICLES_B


class QueryParseError(ValueError):
    """Structured parse failed. Natural language is not a query object (`§23`)."""


class SortDirection(StrEnum):
    ASC = "ASC"
    DESC = "DESC"


class QualifiedRef(ContractModel):
    """One `§7` attribute, named as ``Relation.attribute`` so a trace can print it."""

    relation: Identifier
    attribute: Identifier

    @property
    def qualified(self) -> str:
        return f"{self.relation}.{self.attribute}"


class GlobalEquality(ContractModel):
    """``Relation.attribute = value``. The common plate predicate of Q1."""

    op: Literal[PredicateOp.EQ] = PredicateOp.EQ
    attribute: QualifiedRef
    value: PredicateValue


class GlobalMembership(ContractModel):
    """``Relation.attribute IN (...)``. Q4 names a fleet this way."""

    op: Literal[PredicateOp.IN] = PredicateOp.IN
    attribute: QualifiedRef
    values: tuple[PredicateValue, ...] = Field(min_length=1, max_length=MAX_IN_VALUES)


class GlobalRange(ContractModel):
    """``lower ≤ Relation.attribute ≤ upper``. Q2's sighting window (`§10.5`)."""

    op: Literal[PredicateOp.RANGE] = PredicateOp.RANGE
    attribute: QualifiedRef
    lower: PredicateValue | None = None
    upper: PredicateValue | None = None
    include_lower: bool = True
    include_upper: bool = True

    @model_validator(mode="after")
    def _a_range_has_at_least_one_bound(self) -> Self:
        if self.lower is None and self.upper is None:
            raise ValueError(
                f"{self.attribute.qualified}: an unbounded range is not a restriction"
            )
        return self


type GlobalPredicate = Annotated[
    GlobalEquality | GlobalMembership | GlobalRange,
    Field(discriminator="op"),
]


class EquiJoin(ContractModel):
    """An equijoin over two global attributes.

    The mediator is the only place a join across sources can happen (`§10.4`): wrappers
    accept one relation and a conjunction of predicates. Recording the join here is what
    lets the `§19.3` trace show it rather than implying the sources joined themselves.
    """

    left: QualifiedRef
    right: QualifiedRef

    @model_validator(mode="after")
    def _a_join_has_two_sides(self) -> Self:
        if self.left.relation == self.right.relation:
            raise ValueError(
                f"join {self.left.qualified} = {self.right.qualified} is within one "
                "relation — that is a predicate, not a join"
            )
        return self


class OrderKey(ContractModel):
    attribute: QualifiedRef
    direction: SortDirection = SortDirection.ASC


def _reject_unknown(ref: QualifiedRef) -> None:
    attrs = GLOBAL_ATTRIBUTE_INDEX.get(ref.relation)
    if attrs is None:
        raise ValueError(
            f"unknown relation {ref.relation!r} — not in the §7 global schema"
        )
    if ref.attribute not in attrs:
        raise ValueError(
            f"unknown attribute {ref.relation}.{ref.attribute} — not in the §7 global schema"
        )


def _predicate_attr(predicate: GlobalPredicate) -> QualifiedRef:
    return predicate.attribute


class GlobalQuery(ContractModel):
    """A query over the mediated schema (`§10.1`).

    This is the object the rest of federation consumes. It is serializable so a trace
    can show the query that was actually run (`§19.3`), not a paraphrase of it.
    """

    relations: tuple[Identifier, ...] = Field(min_length=1)
    projections: tuple[QualifiedRef, ...] = ()
    predicates: tuple[GlobalPredicate, ...] = ()
    joins: tuple[EquiJoin, ...] = ()
    order_by: tuple[OrderKey, ...] = ()
    limit: int | None = Field(default=None, ge=1)
    asof: date = DEFAULT_ASOF
    label: Identifier | None = None
    """``Q1``..``Q4`` on the demonstrable fixtures; ``None`` on ad-hoc queries."""

    @model_validator(mode="after")
    def _against_the_global_schema(self) -> Self:
        seen: set[str] = set()
        for name in self.relations:
            if name not in GLOBAL_ATTRIBUTE_INDEX:
                raise ValueError(f"unknown relation {name!r} — not in the §7 global schema")
            if name in seen:
                raise ValueError(f"duplicate relation {name!r}")
            seen.add(name)

        listed = frozenset(self.relations)

        def _in_query(ref: QualifiedRef, *, where: str) -> None:
            _reject_unknown(ref)
            if ref.relation not in listed:
                raise ValueError(
                    f"{where}: relation {ref.relation!r} is not in this query"
                )

        for ref in self.projections:
            _in_query(ref, where="projection")
        for predicate in self.predicates:
            _in_query(_predicate_attr(predicate), where="predicate")
        for join in self.joins:
            _in_query(join.left, where="join")
            _in_query(join.right, where="join")
        for key in self.order_by:
            _in_query(key.attribute, where="order_by")

        attributes = [_predicate_attr(p).qualified for p in self.predicates]
        if len(set(attributes)) != len(attributes):
            raise ValueError(
                "more than one predicate on the same attribute — a contradiction "
                "returns nothing, which looks like a source that holds nothing (§14.2)"
            )

        if len(listed) > 1:
            if not self.joins:
                raise ValueError(
                    "a query over more than one relation needs at least one join; "
                    "a cartesian product is not a restriction"
                )
            if not _relations_are_connected(self.relations, self.joins):
                raise ValueError(
                    "joins do not connect every listed relation — the disconnected "
                    "relation would be a cartesian factor"
                )
        return self

    @property
    def relation_set(self) -> frozenset[str]:
        return frozenset(self.relations)

    def mentions(self, relation: str) -> bool:
        return relation in self.relation_set


def _relations_are_connected(relations: tuple[str, ...], joins: tuple[EquiJoin, ...]) -> bool:
    if not relations:
        return True
    adjacency: dict[str, set[str]] = {name: set() for name in relations}
    for join in joins:
        adjacency[join.left.relation].add(join.right.relation)
        adjacency[join.right.relation].add(join.left.relation)
    start = relations[0]
    pending = [start]
    reached = {start}
    while pending:
        current = pending.pop()
        for neighbour in adjacency[current]:
            if neighbour not in reached:
                reached.add(neighbour)
                pending.append(neighbour)
    return reached == set(relations)


def _looks_like_prose(raw: str | bytes) -> bool:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    stripped = text.lstrip()
    return not stripped.startswith("{") and not stripped.startswith("[")


def parse_query(raw: GlobalQuery | Mapping[str, Any] | str | bytes) -> GlobalQuery:
    """`§10.1` parse: a structured request in, a `GlobalQuery` out.

    Natural language is rejected. The seam `§23` describes is this function's *input*,
    not work this function does.
    """
    if isinstance(raw, GlobalQuery):
        return raw
    if isinstance(raw, Mapping):
        return GlobalQuery.model_validate(raw)
    if _looks_like_prose(raw):
        raise QueryParseError(
            "natural-language input is not a query object (§23, §22); "
            "Part C parses language into this shape — this parser does not"
        )
    return GlobalQuery.model_validate_json(raw)


def _ref(relation: str, attribute: str) -> QualifiedRef:
    return QualifiedRef(relation=relation, attribute=attribute)


def _vrn_join(left: str, right: str) -> EquiJoin:
    return EquiJoin(left=_ref(left, VRN), right=_ref(right, VRN))


def _star_joins(hub: str, others: tuple[str, ...]) -> tuple[EquiJoin, ...]:
    return tuple(_vrn_join(hub, other) for other in others)


Q1_VEHICLE_360: Final[GlobalQuery] = GlobalQuery(
    label="Q1",
    relations=GLOBAL_RELATIONS,
    joins=_star_joins(
        "Vehicle",
        ("Owner", "InsuranceCover", "Sighting", "Legal", "Adverse", "Enforcement"),
    ),
    predicates=(
        GlobalEquality(
            attribute=_ref("Vehicle", VRN),
            value=Q1_VRN,
        ),
    ),
    asof=DEFAULT_ASOF,
)
"""Q1 — Vehicle 360 by plate. All seven relations, five sources (`§10.5`)."""


Q2_UNINSURED_SIGHTED: Final[GlobalQuery] = GlobalQuery(
    label="Q2",
    relations=("Sighting", "InsuranceCover"),
    projections=(
        _ref("Sighting", "camera_id"),
        _ref("Sighting", "seen_at"),
        _ref("Sighting", VRN),
        _ref("InsuranceCover", VRN),
        _ref("InsuranceCover", "cover_status"),
        _ref("InsuranceCover", "policy_no"),
    ),
    joins=(_vrn_join("Sighting", "InsuranceCover"),),
    predicates=(
        GlobalRange(
            attribute=_ref("Sighting", "seen_at"),
            lower=f"{SIGHTING_WINDOW_START.isoformat()}T00:00:00Z",
            upper=f"{DEFAULT_ASOF.isoformat()}T23:59:59Z",
        ),
    ),
    order_by=(OrderKey(attribute=_ref("Sighting", "camera_id")),),
    asof=DEFAULT_ASOF,
)
"""Q2 — Uninsured sighted in a window. `Sighting ⋈ InsuranceCover` (`§10.5`, `§18`).

Aggregation by camera is `§18`'s materialization of this query, not a second query
object: collapsing to counts here would drop the plates the verdict engine still
needs. The window is the corpus sighting span, parameterised by `:asof`.
"""


Q3_ADVERSE_ON_ROAD: Final[GlobalQuery] = GlobalQuery(
    label="Q3",
    relations=("Adverse", "Sighting"),
    joins=(_vrn_join("Adverse", "Sighting"),),
    predicates=(
        GlobalEquality(attribute=_ref("Adverse", "resolution"), value="OPEN"),
    ),
    asof=DEFAULT_ASOF,
)
"""Q3 — Adverse vehicles still on the road. No `InsuranceCover` — proves pruning (`§10.5`)."""


Q4_OWNER_FLEET: Final[GlobalQuery] = GlobalQuery(
    label="Q4",
    relations=(
        "Owner",
        "Vehicle",
        "InsuranceCover",
        "Sighting",
        "Legal",
        "Adverse",
        "Enforcement",
    ),
    joins=_star_joins(
        "Owner",
        ("Vehicle", "InsuranceCover", "Sighting", "Legal", "Adverse", "Enforcement"),
    ),
    predicates=(
        GlobalMembership(
            attribute=_ref("Owner", VRN),
            values=(Q4_VRN_A, Q4_VRN_B),
        ),
    ),
    asof=DEFAULT_ASOF,
)
"""Q4 — Owner's fleet standing. Starts from `Owner`, fans out (`§10.5`).

The named dual-owner plates are the fleet identity: `owner_name` is generated, not a
published fixture, and asserting against a generated string would violate the named-
fixture rule. Entry relation is still `Owner`, so the planner must go rto-first.
"""


DEMONSTRABLE: Final[tuple[GlobalQuery, ...]] = (
    Q1_VEHICLE_360,
    Q2_UNINSURED_SIGHTED,
    Q3_ADVERSE_ON_ROAD,
    Q4_OWNER_FLEET,
)
"""The four `§10.5` queries. Later federation tests import these, not copies of them."""
