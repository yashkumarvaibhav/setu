"""The `§9.3` mapping-rule object (`SETU-0026`, `C§5.3`, `C§6`).

A correspondence is uninterpreted. This is the operational mapping: target, source,
transform, join path, filter, provenance. Compiling it produces a plan, not SQL
(`D-011`). Pseudo-SQL is stored alongside as an explanatory artefact for the report
and for `§19.3`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from mapping.transforms import Transform

JoinKind = Literal["inner", "left"]


@dataclass(frozen=True)
class JoinStep:
    """One hop on a within-source join path (`§9.3`). Never a cross-source key."""

    relation: str
    attribute: str


@dataclass(frozen=True)
class Provenance:
    """The correspondence this rule compiled from (`§9.3`, `§15`).

    `correspondence_id` names the pairing. `accepted_by` / `accepted_at` are filled
    only when the compiler bound an `ACCEPTED` row — a catalog compile without a
    store still names the pairing, so the trace has a rule id even before review.
    """

    correspondence_id: str
    accepted_by: str | None = None
    accepted_at: datetime | None = None


@dataclass(frozen=True)
class MappingRule:
    """One compilable rule. The shape `§9.3` writes as a record, not a string."""

    rule_id: str
    target_relation: str
    target_attribute: str
    source: str | None
    source_relation: str | None
    source_attribute: str | None
    transform: Transform
    join_path: tuple[JoinStep, ...] = ()
    filter: str | None = None
    extras: tuple[str, ...] = ()
    branch: str | None = None
    requires_accepted: bool = True
    provenance: Provenance | None = None

    @property
    def correspondence_id(self) -> str:
        if self.provenance is not None:
            return self.provenance.correspondence_id
        return pairing_label(self)

    def pairing_key(self) -> tuple[str, str, str, str, str] | None:
        if (
            self.source is None
            or self.source_relation is None
            or self.source_attribute is None
        ):
            return None
        return (
            self.source,
            self.source_relation,
            self.source_attribute,
            self.target_relation,
            self.target_attribute,
        )


def pairing_label(rule: MappingRule) -> str:
    if rule.source is None:
        return f"{rule.rule_id}:{rule.target_relation}.{rule.target_attribute}"
    return (
        f"{rule.source}.{rule.source_relation}.{rule.source_attribute}"
        f" → {rule.target_relation}.{rule.target_attribute}"
    )


@dataclass(frozen=True)
class FetchSpec:
    """One wrapper request in the compiled plan (`§9.3.1`, `§10.4`).

    Wrappers accept a relation and predicates, not SQL. A join across relations of
    the same source is a second fetch plus a local join — the mediator cannot ask
    `anpr` to JOIN for it.
    """

    source_id: str
    relation: str
    alias: str
    join: JoinKind | None = None
    on_left: str | None = None
    on_right: str | None = None
    key_predicate: str | None = None
    branch: str | None = None


@dataclass(frozen=True)
class GlobalView:
    """One GAV definition: fetches, rules, explanatory SQL (`C§5.1`, `C§6`)."""

    relation: str
    fetches: tuple[FetchSpec, ...]
    rules: tuple[MappingRule, ...]
    sql: str
    parameters: tuple[str, ...] = ()
    union: bool = False

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.rule_id for rule in self.rules)

    def rules_for(self, attribute: str) -> tuple[MappingRule, ...]:
        return tuple(rule for rule in self.rules if rule.target_attribute == attribute)
