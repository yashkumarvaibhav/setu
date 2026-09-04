"""Query-string to :class:`QueryRequest` (`SETU-0012`, `§10.4`, `D-012`).

The mediator asks `GET /query?relation=theft_report&veh_reg_num=dl8cab1234`. This module
is the only place that turns those parameters into predicates, and it is where the
bounded surface is actually bounded.

Three rules, and each exists because breaking it produces a wrong answer that looks right:

* **An unrecognised parameter is an error, never ignored.** Ignoring
  ``?veh_reg_nun=dl8cab1234`` returns every row in the relation, which is not obviously
  wrong to anyone reading the response. The rejection names what the relation does
  declare, so a typo is one message away from being fixed.
* **An unsupported operator is an error naming the vocabulary.** ``LIKE`` is not here,
  and `D-012` explains why: a prefix predicate in the general surface would let any query
  scan any source, which is what `§10.4` exists to prevent. The damaged-plate case that
  seems to need it has ``/candidates`` instead.
* **A literal is coerced to the attribute's declared type, or rejected.** ``speed_kmph``
  is a FLOAT; comparing it against the string ``"60"`` is a comparison some engines do
  numerically, some lexically, and some refuse. Coercing here — against the descriptor,
  which is where `§11.4` says types come from — means all five wrappers agree.

There is no field, parameter or code path here through which caller-supplied SQL reaches
a database. The output is a validated pydantic model over a closed operator enum.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from common.descriptor import RelationDescriptor, SourceDescriptor
from common.query import (
    MAX_IN_VALUES,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    PredicateValue,
    QueryRequest,
    RangePredicate,
)
from common.vocabulary import AttributeType

RELATION_PARAM = "relation"
RESERVED_PARAMS = frozenset({RELATION_PARAM})

IN_PREFIX = "in:"
RANGE_PREFIX = "range:"
EQ_PREFIX = "eq:"
IN_SEPARATOR = ","
RANGE_SEPARATOR = ".."

# `range:[lo..hi]` — brackets carry the inclusivity flags the contract already has.
# Without a wire spelling for them those flags would be unreachable, which is a worse
# state than not having them: a field nobody can set still has to be read everywhere.
RANGE_SYNTAX = re.compile(r"^(?P<open>[\[(])?(?P<lower>.*?)\.\.(?P<upper>.*?)(?P<close>[\])])?$")

TRUE_LITERALS = frozenset({"true", "t", "yes", "1"})
FALSE_LITERALS = frozenset({"false", "f", "no", "0"})

SUPPORTED = "eq (bare value or 'eq:'), 'in:a,b,c', 'range:lo..hi' (also [lo..hi), (lo..hi])"


class PredicateError(ValueError):
    """The request could not be turned into a bounded query. Always names the fix."""


def parse_query(
    descriptor: SourceDescriptor,
    params: Mapping[str, Sequence[str]],
) -> QueryRequest:
    """Build a validated request, or raise :class:`PredicateError` saying why not."""
    relation_values = params.get(RELATION_PARAM, ())
    if not relation_values:
        raise PredicateError(
            f"missing 'relation' — this source declares "
            f"{_listed(sorted(descriptor.relation_names))}"
        )
    if len(relation_values) > 1:
        raise PredicateError("'relation' given more than once; a query names one relation")
    relation_name = relation_values[0]
    if relation_name not in descriptor.relation_names:
        raise PredicateError(
            f"unknown relation {relation_name!r} — this source declares "
            f"{_listed(sorted(descriptor.relation_names))}"
        )
    relation = descriptor.relation(relation_name)

    predicates: list[Predicate] = []
    for name, values in params.items():
        if name in RESERVED_PARAMS:
            continue
        if name not in relation.attribute_names:
            raise PredicateError(
                f"{relation_name} declares no attribute {name!r}. A parameter that is "
                f"silently ignored returns rows that look right and are not (§10.4). "
                f"Declared: {_listed(sorted(relation.attribute_names))}"
            )
        if len(values) > 1:
            raise PredicateError(
                f"{name}: given {len(values)} times. One restriction per attribute — two "
                f"are either redundant or contradictory, and a contradiction returns "
                f"nothing, which reads as a source that holds nothing (§14.2). A range "
                f"carries both bounds in one parameter."
            )
        predicates.append(_predicate(relation, name, values[0]))
    return QueryRequest(relation=relation_name, predicates=tuple(predicates))


def _predicate(relation: RelationDescriptor, name: str, raw: str) -> Predicate:
    declared = _declared_type(relation, name)
    if raw.startswith(IN_PREFIX):
        return _membership(name, raw[len(IN_PREFIX) :], declared)
    if raw.startswith(RANGE_PREFIX):
        return _range(name, raw[len(RANGE_PREFIX) :], declared)
    if raw.startswith(EQ_PREFIX):
        raw = raw[len(EQ_PREFIX) :]
    _reject_unknown_operator(name, raw)
    return EqualityPredicate(attribute=name, value=_coerce(name, raw, declared))


def _reject_unknown_operator(name: str, raw: str) -> None:
    """`like:`, `gt:`, `regex:` and friends must fail loudly, not become an equality.

    Treating ``like:ZZ0A%`` as a literal string would match nothing and report it as a
    source holding no such vehicle — `§14.2`'s confusion arriving through the parser.
    """
    head, sep, _ = raw.partition(":")
    if sep and head and head.isalpha() and head.islower() and len(head) <= 12:
        raise PredicateError(
            f"{name}: operator {head!r} is not in the query vocabulary. Supported: "
            f"{SUPPORTED}. There is no prefix or pattern operator on purpose — it would "
            f"let any query scan any source (§10.4); an OCR-damaged plate uses "
            f"/candidates instead (D-012)."
        )


def _membership(name: str, body: str, declared: AttributeType) -> MembershipPredicate:
    parts = [part for part in body.split(IN_SEPARATOR) if part != ""]
    if not parts:
        raise PredicateError(f"{name}: 'in:' with no values is not a restriction")
    if len(parts) > MAX_IN_VALUES:
        raise PredicateError(
            f"{name}: {len(parts)} values exceeds the cap of {MAX_IN_VALUES} — an "
            f"unbounded IN list is a full scan with extra steps (§10.4)"
        )
    return MembershipPredicate(
        attribute=name,
        values=tuple(_coerce(name, part, declared) for part in parts),
    )


def _range(name: str, body: str, declared: AttributeType) -> RangePredicate:
    match = RANGE_SYNTAX.match(body)
    if match is None or RANGE_SEPARATOR not in body:
        raise PredicateError(
            f"{name}: expected 'range:lo..hi' with either bound optional; got {body!r}"
        )
    lower_text = match.group("lower")
    upper_text = match.group("upper")
    if not lower_text and not upper_text:
        raise PredicateError(
            f"{name}: 'range:..' has no bound — an unbounded range asks the source for "
            f"everything it has (§10.4)"
        )
    return RangePredicate(
        attribute=name,
        lower=_coerce(name, lower_text, declared) if lower_text else None,
        upper=_coerce(name, upper_text, declared) if upper_text else None,
        include_lower=match.group("open") != "(",
        include_upper=match.group("close") != ")",
    )


def _declared_type(relation: RelationDescriptor, name: str) -> AttributeType:
    for attribute in relation.attributes:
        if attribute.name == name:
            return attribute.declared_type
    raise PredicateError(f"{relation.name} declares no attribute {name!r}")


def _coerce(name: str, raw: str, declared: AttributeType) -> PredicateValue:
    """Literal to the attribute's declared type (`§11.4`), or a message saying why not.

    Dates stay strings. `§11.2` reads the spelling from the descriptor and the mediator
    inverts a canonical date into the source's own format on the way down (`§10.2`), so a
    wrapper that parsed one here would be re-deciding something already decided, in a
    place with less information.
    """
    try:
        match declared:
            case AttributeType.INTEGER:
                return int(raw)
            case AttributeType.FLOAT | AttributeType.DECIMAL:
                return float(raw)
            case AttributeType.BOOLEAN:
                lowered = raw.lower()
                if lowered in TRUE_LITERALS:
                    return True
                if lowered in FALSE_LITERALS:
                    return False
                raise ValueError(raw)
            case _:
                return raw
    except ValueError as exc:
        raise PredicateError(
            f"{name}: {raw!r} is not a valid {declared.value.lower()}"
        ) from exc


def _listed(names: Sequence[str]) -> str:
    return ", ".join(names) if names else "(none)"
