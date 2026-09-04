"""Bounded predicates to parameterised SQL (`SETU-0013`.., `§10.4`).

Four of the five sources are SQL engines, so the translation from the predicate
vocabulary to a ``WHERE`` clause is written once here rather than four times. It is pure:
nothing in this module opens a connection or knows which source it is serving.

**Every literal is a bound parameter, always.** There is no branch that formats a value
into the statement text — not for numbers, not for values the caller "obviously" cannot
control. A translator with one such shortcut is a translator with one injection point,
and the whole reason `§10.4` gives the mediator predicates instead of SQL is so that this
layer is the only place where anything becomes SQL at all.

Identifiers are the one thing that cannot be a parameter, so they are checked against the
relation descriptor by the caller and re-checked here against a conservative pattern. The
double check is deliberate: the first is a correctness check the parser does anyway, and
the second is what stops a future refactor that skips the first from becoming a hole.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from common.query import (
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    PredicateValue,
    QueryRequest,
    RangePredicate,
)

SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class Placeholder(StrEnum):
    """How this driver spells a bound parameter."""

    QMARK = "?"
    """``sqlite3``."""

    FORMAT = "%s"
    """``pymysql`` and ``psycopg``."""


class UnsafeIdentifier(ValueError):
    """A relation or attribute name that will not be put into a statement."""


@dataclass(frozen=True)
class Translated:
    """A ``WHERE`` clause and its parameters, in the driver's own placeholder style."""

    where: str
    """Empty when there are no predicates — the caller omits ``WHERE`` entirely rather
    than emitting ``WHERE 1=1``, which is a scan that reads as a restriction."""

    params: tuple[PredicateValue, ...]

    def statement(self, relation: str, columns: Sequence[str]) -> str:
        """``SELECT <columns> FROM <relation>`` with this clause appended."""
        safe_relation = identifier(relation)
        projection = ", ".join(identifier(column) for column in columns)
        sql = f"SELECT {projection} FROM {safe_relation}"
        return f"{sql} WHERE {self.where}" if self.where else sql


def identifier(name: str) -> str:
    """Refuse anything that is not a conservative unquoted SQL identifier."""
    if not SAFE_IDENTIFIER.fullmatch(name):
        raise UnsafeIdentifier(f"refusing to put {name!r} into a statement")
    return name


def translate(request: QueryRequest, placeholder: Placeholder) -> Translated:
    """One conjunctive restriction, as a clause and its bound parameters."""
    clauses: list[str] = []
    params: list[PredicateValue] = []
    for predicate in request.predicates:
        clause, values = _clause(predicate, placeholder)
        clauses.append(clause)
        params.extend(values)
    return Translated(where=" AND ".join(clauses), params=tuple(params))


def _clause(
    predicate: Predicate, placeholder: Placeholder
) -> tuple[str, list[PredicateValue]]:
    mark = placeholder.value
    column = identifier(predicate.attribute)
    match predicate:
        case EqualityPredicate(value=value):
            return f"{column} = {mark}", [value]
        case MembershipPredicate(values=values):
            marks = ", ".join(mark for _ in values)
            return f"{column} IN ({marks})", list(values)
        case RangePredicate():
            parts: list[str] = []
            bound: list[PredicateValue] = []
            if predicate.lower is not None:
                parts.append(f"{column} {'>=' if predicate.include_lower else '>'} {mark}")
                bound.append(predicate.lower)
            if predicate.upper is not None:
                parts.append(f"{column} {'<=' if predicate.include_upper else '<'} {mark}")
                bound.append(predicate.upper)
            # The contract guarantees at least one bound, so this is never empty.
            return "(" + " AND ".join(parts) + ")", bound
        case _:
            raise AssertionError(f"unhandled predicate {predicate!r}")
