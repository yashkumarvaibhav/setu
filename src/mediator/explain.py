"""Explain a global query as unfolded source subqueries (`SETU-0029`, `§19.3`).

Owner check: `uv run python -m src.mediator.explain --vrn DL8CAB1234`.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from common.descriptor import SourceDescriptor  # noqa: E402
from common.query import EqualityPredicate, MembershipPredicate, RangePredicate  # noqa: E402
from mediator.query import DEMONSTRABLE, GlobalQuery  # noqa: E402
from mediator.reformulate import UnfoldResult, q1_for_vrn, reformulate  # noqa: E402


def load_wrapper_descriptors() -> dict[str, SourceDescriptor]:
    """The five wrapper descriptors. Imported here so `reformulate` stays catalog-free."""
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.insurance import DESCRIPTOR as INSURANCE
    from wrappers.morth import DESCRIPTOR as MORTH
    from wrappers.rto import DESCRIPTOR as RTO
    from wrappers.theft import DESCRIPTOR as THEFT

    return {
        "anpr": ANPR,
        "insurance": INSURANCE,
        "morth": MORTH,
        "rto": RTO,
        "theft": THEFT,
    }


def format_unfolding(result: UnfoldResult) -> str:
    lines = [
        f"global query {result.query.label or '(ad-hoc)'}",
        f"  relations: {', '.join(result.query.relations)}",
        f"  :asof = {result.query.asof.isoformat()}",
        "",
        "unfolding",
    ]
    for step in result.trace:
        extra = f"  [{step.inverted_literal}]" if step.inverted_literal else ""
        lines.append(f"  {step.kind}: {step.detail}{extra}")
    lines.append("")
    lines.append("subqueries")
    for item in result.subqueries:
        lines.append(f"  {item.source_id}.{item.request.relation}")
        if not item.request.predicates:
            lines.append("    (no pushed predicate)")
            continue
        for pred in item.request.predicates:
            lines.append(f"    {_format_pred(pred)}")
    return "\n".join(lines) + "\n"


def _format_pred(pred: object) -> str:
    if isinstance(pred, EqualityPredicate):
        return f"{pred.attribute} = {pred.value!r}"
    if isinstance(pred, MembershipPredicate):
        return f"{pred.attribute} IN {pred.values!r}"
    if isinstance(pred, RangePredicate):
        return f"{pred.attribute} RANGE {pred.lower!r} .. {pred.upper!r}"
    return repr(pred)


def _query_from_args(label: str | None, vrn: str | None) -> GlobalQuery:
    if vrn is not None:
        return q1_for_vrn(vrn)
    if label is None:
        return q1_for_vrn("DL8CAB1234")
    for query in DEMONSTRABLE:
        if query.label == label:
            return query
    known = ", ".join(q.label or "?" for q in DEMONSTRABLE)
    raise SystemExit(f"unknown query {label!r} — known: {known}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.mediator.explain",
        description="Unfold a global query and print inverted source literals (§10.2).",
    )
    parser.add_argument("--vrn", help="canonical plate; unfolds Q1 for this value")
    parser.add_argument("--query", metavar="Q", help="Q1, Q2, Q3, or Q4")
    args = parser.parse_args(argv)
    query = _query_from_args(args.query, args.vrn)
    result = reformulate(query, load_wrapper_descriptors())
    sys.stdout.write(format_unfolding(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
