"""GAV reformulation: view unfolding and predicate inversion (`SETU-0029`, `§10.2`).

A global query over `§7` is rewritten as wrapper `QueryRequest`s by substituting
each relation with its `SETU-0026` view (`C§5.1` — reformulation reduces to
unfolding) and pushing predicates through the substitution.

Pushdown is legal only because predicates are **inverted** into each source's
declared spelling (`D-005`, `§4.6`). Formats come from descriptors, never from a
table this module owns. Without inversion the mediator would fetch whole relations
and filter locally, which is federation in name only.

Two refusals, both `§14.2` arriving by a side door if skipped:

* A plate that is not exactly resolvable is not inverted into five exact literals
  that match nothing. It is routed to `§12.1` stage 1 (`D-012`).
* A predicate that cannot be inverted is refused, not dropped. Dropping it would
  send an unrestricted fetch that looks like slowness with no cause.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from common.descriptor import SourceDescriptor
from common.query import (
    MAX_IN_VALUES,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    RangePredicate,
)
from common.vocabulary import DATE_FORMAT_PATTERN, DateFormat, PlateFormat
from mapping.rules import FetchSpec, GlobalView, MappingRule
from mapping.transforms import Composed, Identity, Normalize
from mapping.views import GAV_VIEWS, view_named
from match.global_schema import VRN
from mediator.normalize import canon_vrn
from mediator.query import (
    Q1_VEHICLE_360,
    GlobalEquality,
    GlobalMembership,
    GlobalPredicate,
    GlobalQuery,
    GlobalRange,
)

CANONICAL_GROUPS: Final[re.Pattern[str]] = re.compile(
    r"^(?:([A-Z]{2})([0-9]{1,2})([A-Z]{1,3})([0-9]{4})|([0-9]{2})(BH)([0-9]{4})([A-Z]{1,2}))$"
)
"""D-076: state/RTO/series/number or year/BH/number/series; no OCR repair."""

_LEGACY_GROUPS: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z]{2})([0-9][A-Z])([A-Z]{2})([0-9]{4})$"
)
"""Preserve `§4.6` source grouping: DL 8C AB 1234 and the reserved ZZ corpus."""


class NeedsIdentityResolution(ValueError):
    """The plate is not an exact canonical value. Invert it and five sources answer
    'nothing found'; that is `§14.2` by a side door. `§12.1` stage 1 is the path.
    """

    def __init__(self, plate: str) -> None:
        self.plate = plate
        super().__init__(
            f"plate {plate!r} is not exactly resolvable — route to §12.1 stage 1 "
            "rather than inverting it into exact source literals (D-012, §14.2)"
        )


class UnpushablePredicate(ValueError):
    """A predicate that cannot be inverted. Refused, never silently dropped."""

    def __init__(self, qualified: str, reason: str) -> None:
        self.qualified = qualified
        super().__init__(f"cannot invert {qualified}: {reason}")


@dataclass(frozen=True)
class TraceStep:
    """One unfolding or inversion step, for the `§19.3` trace."""

    kind: str
    detail: str
    source_id: str | None = None
    source_relation: str | None = None
    inverted_literal: str | None = None


@dataclass(frozen=True)
class SourceSubquery:
    """One wrapper request produced by unfolding. Not SQL (`§10.4`, `D-011`)."""

    source_id: str
    request: QueryRequest


@dataclass(frozen=True)
class UnfoldResult:
    query: GlobalQuery
    subqueries: tuple[SourceSubquery, ...]
    trace: tuple[TraceStep, ...]

    @property
    def source_ids(self) -> frozenset[str]:
        return frozenset(item.source_id for item in self.subqueries)


def render_plate(canon: str, plate_format: PlateFormat) -> str:
    """Canonical compact-upper → a source's declared spelling. Inverse of `canon_vrn`."""
    matched = _LEGACY_GROUPS.fullmatch(canon) or CANONICAL_GROUPS.fullmatch(canon)
    if matched is None:
        raise NeedsIdentityResolution(canon)
    groups = tuple(part for part in matched.groups() if part is not None)
    if plate_format is PlateFormat.SPACED_UPPER:
        return " ".join(groups)
    if plate_format is PlateFormat.HYPHENATED_UPPER:
        return "-".join(groups)
    if plate_format is PlateFormat.COMPACT_UPPER:
        return canon
    if plate_format is PlateFormat.COMPACT_LOWER:
        return canon.lower()
    raise UnpushablePredicate("vrn", f"unknown plate format {plate_format!r}")


def exact_canonical(value: object) -> str:
    """Normalize then demand a D-076 plate shape. Anything else is an identity problem."""
    canon = canon_vrn(value)
    if CANONICAL_GROUPS.fullmatch(canon) is None:
        raise NeedsIdentityResolution(str(value))
    return canon


def plate_literals(canon: str, plate_format: PlateFormat) -> tuple[str, ...]:
    """Exact source spellings for common state/Bharat shapes, including native edits.

    Preserve the legacy corpus's declared literal. Other state/Bharat shapes may be
    entered compact through native editors even on a grouped source. These four
    equivalent spellings stay bounded and never repair OCR characters.
    """
    declared = render_plate(canon, plate_format)
    if _LEGACY_GROUPS.fullmatch(canon):
        return (declared,)
    return tuple(dict.fromkeys((declared, *(render_plate(canon, fmt) for fmt in PlateFormat))))


def invert_temporal(value: object, fmt: DateFormat) -> str:
    """A global ISO instant, rewritten in the source's declared format. Never guessed."""
    parsed: datetime | date
    if isinstance(value, date):
        parsed = value
    else:
        text = str(value)
        try:
            parsed = datetime.strptime(text, DATE_FORMAT_PATTERN[DateFormat.ISO_TIMESTAMP_UTC])
        except ValueError:
            parsed = datetime.strptime(text, DATE_FORMAT_PATTERN[DateFormat.ISO_DATE]).date()
    pattern = DATE_FORMAT_PATTERN[fmt]
    if isinstance(parsed, datetime):
        return parsed.strftime(pattern)
    if fmt is DateFormat.ISO_TIMESTAMP_UTC:
        return datetime(parsed.year, parsed.month, parsed.day).strftime(pattern)
    return parsed.strftime(pattern)


def reformulate(
    query: GlobalQuery,
    descriptors: Mapping[str, SourceDescriptor],
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> UnfoldResult:
    """Unfold `query` into per-source `QueryRequest`s, with a trace."""
    del views
    trace: list[TraceStep] = []
    buckets: dict[tuple[str, str], list[Predicate]] = {}
    vrn_pred = _vrn_predicate(query)
    if vrn_pred is not None:
        _demand_exact(vrn_pred)
    # Each state/Bharat identity can expand to four exact spellings. Split the
    # global membership before unfolding so every wrapper predicate stays capped.
    batch_size = MAX_IN_VALUES // len(PlateFormat)
    if (
        isinstance(vrn_pred, GlobalMembership)
        and len(vrn_pred.values) > batch_size
        and any(not _LEGACY_GROUPS.fullmatch(exact_canonical(v)) for v in vrn_pred.values)
    ):
        parts = []
        for start in range(0, len(vrn_pred.values), batch_size):
            member = vrn_pred.model_copy(
                update={"values": vrn_pred.values[start : start + batch_size]}
            )
            predicates = tuple(member if p is vrn_pred else p for p in query.predicates)
            parts.append(
                reformulate(query.model_copy(update={"predicates": predicates}), descriptors)
            )
        return UnfoldResult(
            query=query,
            subqueries=tuple(s for part in parts for s in part.subqueries),
            trace=tuple(t for part in parts for t in part.trace),
        )

    for relation_name in query.relations:
        view = view_named(relation_name)
        trace.append(
            TraceStep(
                kind="unfold",
                detail=(
                    f"unfold {relation_name} → "
                    + ", ".join(f"{f.source_id}.{f.relation}" for f in view.fetches)
                ),
            )
        )
        local = [
            pred
            for pred in query.predicates
            if pred.attribute.relation == relation_name and pred.attribute.attribute != VRN
        ]
        for fetch in view.fetches:
            pushed = _predicates_for_fetch(
                view=view,
                fetch=fetch,
                vrn_pred=vrn_pred,
                local=local,
                descriptors=descriptors,
                trace=trace,
            )
            if not pushed and fetch.key_predicate is None:
                continue
            key = (fetch.source_id, fetch.relation)
            existing = buckets.setdefault(key, [])
            for predicate in pushed:
                _merge_predicate(existing, predicate)

    subqueries = tuple(
        SourceSubquery(
            source_id=source_id,
            request=QueryRequest(relation=relation, predicates=tuple(preds)),
        )
        for (source_id, relation), preds in sorted(buckets.items())
    )
    return UnfoldResult(query=query, subqueries=subqueries, trace=tuple(trace))


def _vrn_predicate(query: GlobalQuery) -> GlobalPredicate | None:
    found = [pred for pred in query.predicates if pred.attribute.attribute == VRN]
    return found[0] if found else None


def _demand_exact(pred: GlobalPredicate) -> None:
    if isinstance(pred, GlobalEquality):
        exact_canonical(pred.value)
        return
    if isinstance(pred, GlobalMembership):
        for value in pred.values:
            exact_canonical(value)
        return
    raise UnpushablePredicate(pred.attribute.qualified, "a vrn predicate is equality or IN")


def _predicates_for_fetch(
    *,
    view: GlobalView,
    fetch: FetchSpec,
    vrn_pred: GlobalPredicate | None,
    local: Sequence[GlobalPredicate],
    descriptors: Mapping[str, SourceDescriptor],
    trace: list[TraceStep],
) -> list[Predicate]:
    descriptor = descriptors.get(fetch.source_id)
    if descriptor is None:
        raise UnpushablePredicate(
            fetch.source_id, f"no descriptor for source {fetch.source_id!r}"
        )
    pushed: list[Predicate] = []
    if vrn_pred is not None and fetch.key_predicate is not None:
        attribute = descriptor.shared_key.attribute
        if fetch.relation in descriptor.shared_key.relations:
            inverted = _invert_vrn_predicate(
                vrn_pred, descriptor.shared_key.plate_format, attribute
            )
            pushed.append(inverted)
            literal = _predicate_literal(inverted)
            trace.append(
                TraceStep(
                    kind="invert",
                    detail=(
                        f"invert {vrn_pred.attribute.qualified} → "
                        f"{fetch.source_id}.{fetch.relation}.{attribute} = {literal!r} "
                        f"({descriptor.shared_key.plate_format.value})"
                    ),
                    source_id=fetch.source_id,
                    source_relation=fetch.relation,
                    inverted_literal=str(literal),
                )
            )
    for pred in local:
        converted = _invert_local(
            pred, view=view, fetch=fetch, descriptor=descriptor, trace=trace
        )
        if converted is not None:
            pushed.append(converted)
    return pushed


def _invert_vrn_predicate(
    pred: GlobalPredicate, plate_format: PlateFormat, attribute: str
) -> Predicate:
    if isinstance(pred, GlobalEquality):
        canon = exact_canonical(pred.value)
        values = plate_literals(canon, plate_format)
        if len(values) == 1:
            return EqualityPredicate(attribute=attribute, value=values[0])
        return MembershipPredicate(attribute=attribute, values=values)
    if isinstance(pred, GlobalMembership):
        values = tuple(dict.fromkeys(
            literal for value in pred.values
            for literal in plate_literals(exact_canonical(value), plate_format)
        ))
        return MembershipPredicate(attribute=attribute, values=values)
    raise UnpushablePredicate(pred.attribute.qualified, "vrn range is not a plate identity")


def _invert_local(
    pred: GlobalPredicate,
    *,
    view: GlobalView,
    fetch: FetchSpec,
    descriptor: SourceDescriptor,
    trace: list[TraceStep],
) -> Predicate | None:
    rules = [
        rule
        for rule in view.rules
        if rule.target_attribute == pred.attribute.attribute
        and rule.source == fetch.source_id
        and rule.source_relation == fetch.relation
        and rule.source_attribute is not None
    ]
    if not rules:
        return None
    rule = rules[0]
    source_attr = rule.source_attribute
    assert source_attr is not None
    if not _invertible(rule):
        raise UnpushablePredicate(
            pred.attribute.qualified,
            f"transform {rule.transform.describe()} has no inverse — refusing rather "
            "than fetching the whole relation unpushed (§10.2)",
        )
    date_fmt = _source_date_format(descriptor, fetch.relation, source_attr)
    converted = _convert_predicate(pred, source_attr, rule, date_fmt)
    trace.append(
        TraceStep(
            kind="invert",
            detail=(
                f"invert {pred.attribute.qualified} → "
                f"{fetch.source_id}.{fetch.relation}.{source_attr}"
            ),
            source_id=fetch.source_id,
            source_relation=fetch.relation,
            inverted_literal=_predicate_literal(converted),
        )
    )
    return converted


def _invertible(rule: MappingRule) -> bool:
    transform = rule.transform
    if isinstance(transform, Identity):
        return True
    if isinstance(transform, Normalize) and transform.fn in {"canon_vrn", "to_date"}:
        return True
    if isinstance(transform, Composed):
        return _is_plate_transform(transform)
    return False


def _source_date_format(
    descriptor: SourceDescriptor, relation: str, attribute: str
) -> DateFormat | None:
    for item in descriptor.relation(relation).attributes:
        if item.name == attribute:
            return item.date_format
    return None


def _convert_predicate(
    pred: GlobalPredicate,
    source_attr: str,
    rule: MappingRule,
    date_fmt: DateFormat | None,
) -> Predicate:
    fmt = date_fmt
    if isinstance(rule.transform, Normalize) and rule.transform.fn == "to_date":
        fmt = rule.transform.date_format or date_fmt
    if isinstance(pred, GlobalEquality):
        return EqualityPredicate(
            attribute=source_attr, value=_convert_value(pred.value, rule, fmt)
        )
    if isinstance(pred, GlobalMembership):
        return MembershipPredicate(
            attribute=source_attr,
            values=tuple(_convert_value(v, rule, fmt) for v in pred.values),
        )
    assert isinstance(pred, GlobalRange)
    return RangePredicate(
        attribute=source_attr,
        lower=None if pred.lower is None else _convert_value(pred.lower, rule, fmt),
        upper=None if pred.upper is None else _convert_value(pred.upper, rule, fmt),
        include_lower=pred.include_lower,
        include_upper=pred.include_upper,
    )


def _convert_value(
    value: object, rule: MappingRule, date_fmt: DateFormat | None
) -> str | int | float | bool:
    if _is_plate_transform(rule.transform):
        if not isinstance(value, str | int | float | bool):
            raise UnpushablePredicate(rule.target_attribute, "plate literal is not a value")
        return render_plate(exact_canonical(value), PlateFormat.COMPACT_UPPER)
    if date_fmt is not None or (
        isinstance(rule.transform, Normalize) and rule.transform.fn == "to_date"
    ):
        if date_fmt is None:
            raise UnpushablePredicate(
                rule.target_attribute, "date transform without a declared format"
            )
        return invert_temporal(value, date_fmt)
    if isinstance(value, str | int | float | bool):
        return value
    raise UnpushablePredicate(rule.target_attribute, "literal is not a predicate value")


def _is_plate_transform(transform: object) -> bool:
    if isinstance(transform, Normalize) and transform.fn == "canon_vrn":
        return True
    if isinstance(transform, Composed):
        return _is_plate_transform(transform.outer) or _is_plate_transform(transform.inner)
    return False


def _predicate_literal(pred: Predicate) -> str | None:
    if isinstance(pred, EqualityPredicate):
        return str(pred.value)
    if isinstance(pred, MembershipPredicate):
        return ", ".join(str(value) for value in pred.values)
    if pred.lower is not None:
        return str(pred.lower)
    if pred.upper is not None:
        return str(pred.upper)
    return None


def _merge_predicate(existing: list[Predicate], incoming: Predicate) -> None:
    for held in existing:
        if held.attribute == incoming.attribute:
            if held == incoming:
                return
            raise UnpushablePredicate(
                incoming.attribute,
                "unfolding produced two different restrictions on the same source attribute",
            )
    existing.append(incoming)


def q1_for_vrn(vrn: str) -> GlobalQuery:
    """Q1 with the caller's plate — the owner-check shape (`§10.5`)."""
    first = Q1_VEHICLE_360.predicates[0]
    assert isinstance(first, GlobalEquality)
    return Q1_VEHICLE_360.model_copy(
        update={"predicates": (GlobalEquality(attribute=first.attribute, value=vrn),)}
    )
