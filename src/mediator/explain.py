"""Explain a global query as unfolded subqueries, a federated plan, or a fused record.

Owner check (`SETU-0033`): `uv run python -m src.mediator.explain --vrn ZZ0AAA0010 --json`
prints two policies and a contested cover field. `--query Q3 --plan-only` still
shows the prune (`SETU-0030`). `--verdict` prints the `§14` standing (`SETU-0035`).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
_APP = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from common.descriptor import SourceDescriptor  # noqa: E402
from common.query import EqualityPredicate, MembershipPredicate, RangePredicate  # noqa: E402
from common.result import SourceResult  # noqa: E402
from mediator.catalog import SourceCatalog  # noqa: E402
from mediator.execute import SourceState, format_executed_plan, run_execute  # noqa: E402
from mediator.fuse import FusionInput, format_fusion_json, fuse  # noqa: E402
from mediator.normalize import NormalizedRows, canon_vrn, normalize_result  # noqa: E402
from mediator.plan import compile_plan, format_query_plan  # noqa: E402
from mediator.query import DEMONSTRABLE, GlobalQuery  # noqa: E402
from mediator.reformulate import UnfoldResult, q1_for_vrn, reformulate  # noqa: E402
from mediator.verdict import decide_from_fusion, format_verdict  # noqa: E402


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
        description=(
            "Unfold a global query, print the §10.3 plan, and optionally dispatch it."
        ),
    )
    parser.add_argument("--vrn", help="canonical plate; unfolds Q1 for this value")
    parser.add_argument("--query", metavar="Q", help="Q1, Q2, Q3, or Q4")
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help="print the plan without dispatching (no wrapper calls)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="dispatch Q1 for --vrn and print the fused record as JSON (§13)",
    )
    parser.add_argument(
        "--verdict",
        action="store_true",
        help="dispatch Q1 for --vrn and print the §14 verdict (live wrappers)",
    )
    args = parser.parse_args(argv)
    descriptors = load_wrapper_descriptors()
    query = _query_from_args(args.query, args.vrn)
    unfold = reformulate(query, descriptors)
    catalog = SourceCatalog.from_app(_APP)
    plan = compile_plan(unfold, descriptors, catalog.registrations)
    if args.json or args.verdict:
        if args.vrn is None:
            raise SystemExit("--json/--verdict requires --vrn")
        executed = run_execute(plan, catalog, descriptors)
        results: dict[tuple[str, str], SourceResult[NormalizedRows]] = {}
        for key, result in executed.results.items():
            source_id, _relation = key
            results[key] = normalize_result(result, descriptors[source_id])
        fusion = FusionInput(
            vrn=canon_vrn(args.vrn),
            asof=query.asof,
            results=results,
            descriptors=descriptors,
        )
        if args.json:
            sys.stdout.write(format_fusion_json(fuse(fusion)))
        if args.verdict:
            pruned = {
                item.source_id: item.reason
                for item in executed.sources
                if item.state is SourceState.PRUNED
            }
            document = decide_from_fusion(fusion, pruned=pruned or None)
            sys.stdout.write(format_verdict(document))
        return 0
    sys.stdout.write(format_unfolding(unfold))
    sys.stdout.write("\n")
    sys.stdout.write(format_query_plan(plan))
    dispatch = args.query is not None and not args.plan_only
    if dispatch:
        executed = run_execute(plan, catalog, descriptors)
        sys.stdout.write("\n")
        sys.stdout.write(format_executed_plan(executed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
