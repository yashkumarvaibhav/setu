"""Explain a global query as unfolded subqueries, a federated plan, or a fused record.

Owner check (`SETU-0037`): `uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace`
prints the global query, five source-side subqueries, five inverted literals,
per-source timings, and the verdict. `--query Q3 --plan-only` still shows the
prune (`SETU-0030`). `--verdict` after a stopped source prints PARTIAL (`SETU-0036`).
The GUI that will render this is `SETU-0040`; this CLI is the P04 demo path.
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
from common.verdict import VerdictDocument  # noqa: E402
from mediator.catalog import SourceCatalog  # noqa: E402
from mediator.drift import SchemaDriftError  # noqa: E402
from mediator.evaluate import evaluate_query  # noqa: E402
from mediator.execute import ExecutedPlan, format_executed_plan, run_execute  # noqa: E402
from mediator.fuse import format_fusion_json  # noqa: E402
from mediator.plan import QueryPlan, compile_plan, format_query_plan  # noqa: E402
from mediator.query import (  # noqa: E402
    DEMONSTRABLE,
    GlobalEquality,
    GlobalMembership,
    GlobalQuery,
)
from mediator.reformulate import UnfoldResult, q1_for_vrn, reformulate  # noqa: E402
from mediator.session import open_session  # noqa: E402
from mediator.verdict import format_verdict  # noqa: E402

_SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")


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


def format_literals(result: UnfoldResult) -> str:
    """One global predicate, five source-side spellings, side by side (`§10.2`, `§4.6`).

    Insurance and morth both declare compact-upper, so two of the five literals
    coincide. The five *subqueries* still differ: five attribute names, five
    wrappers. Collapsing them into four rows would hide a source.
    """
    lines = [
        "literals",
        "  one global predicate inverted into five source-side spellings (§10.2)",
    ]
    global_line = _global_predicate_line(result.query)
    if global_line is not None:
        lines.append(f"  global     {global_line}")
    chosen: dict[str, tuple[str, str]] = {}
    for step in result.trace:
        if step.kind != "invert" or step.source_id is None or step.inverted_literal is None:
            continue
        if step.source_id in chosen:
            continue
        target = _invert_target(step.detail)
        chosen[step.source_id] = (target, step.inverted_literal)
    for source_id in _SOURCE_ORDER:
        row = chosen.get(source_id)
        if row is None:
            continue
        target, literal = row
        lines.append(f"  {source_id:<11}{target} = {literal!r}")
    return "\n".join(lines) + "\n"


def format_trace(
    unfold: UnfoldResult,
    plan: QueryPlan,
    executed: ExecutedPlan,
    verdict: VerdictDocument | None = None,
) -> str:
    """The captured §10.1 walk for the P04 demo: unfold, invert, plan, time, verdict."""
    parts = [
        format_unfolding(unfold),
        format_literals(unfold),
        format_query_plan(plan),
        format_executed_plan(executed),
    ]
    if verdict is not None:
        parts.append(format_verdict(verdict))
    return "\n".join(part.rstrip("\n") for part in parts) + "\n"


def _global_predicate_line(query: GlobalQuery) -> str | None:
    if not query.predicates:
        return None
    pred = query.predicates[0]
    if isinstance(pred, GlobalEquality):
        return f"{pred.attribute.qualified} = {pred.value!r}"
    if isinstance(pred, GlobalMembership):
        return f"{pred.attribute.qualified} IN {pred.values!r}"
    return f"{pred.attribute.qualified} {pred.op.value}"


def _invert_target(detail: str) -> str:
    """`invert Vehicle.vrn → anpr.plate_reads.plate_text = '…' (SPACED_UPPER)` → the target."""
    if "→" in detail:
        rhs = detail.split("→", 1)[1]
        if " = " in rhs:
            return rhs.split(" = ", 1)[0].strip()
        return rhs.strip()
    return detail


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
    parser.add_argument(
        "--trace",
        action="store_true",
        help=(
            "dispatch Q1 for --vrn and print the federation trace: global query, "
            "five subqueries, five inverted literals, per-source timings, verdict"
        ),
    )
    args = parser.parse_args(argv)
    descriptors = load_wrapper_descriptors()
    query = _query_from_args(args.query, args.vrn)
    unfold = reformulate(query, descriptors)
    catalog = SourceCatalog.from_app(_APP)
    plan = compile_plan(unfold, descriptors, catalog.registrations)
    if args.trace:
        if args.vrn is None:
            raise SystemExit("--trace requires --vrn")
        try:
            open_session(catalog, descriptors)
        except SchemaDriftError as exc:
            sys.stderr.write(str(exc))
            return 2
        evaluation = evaluate_query(query, catalog, descriptors)
        sys.stdout.write(
            format_trace(unfold, evaluation.plan, evaluation.executed, evaluation.verdict)
        )
        return 0
    if args.json or args.verdict:
        if args.vrn is None:
            raise SystemExit("--json/--verdict requires --vrn")
        try:
            open_session(catalog, descriptors)
        except SchemaDriftError as exc:
            sys.stderr.write(str(exc))
            return 2
        evaluation = evaluate_query(query, catalog, descriptors)
        if args.json:
            if evaluation.fused is None:
                raise SystemExit("fused record was not assembled")
            sys.stdout.write(format_fusion_json(evaluation.fused))
        if args.verdict:
            if evaluation.verdict is None:
                raise SystemExit("no verdict — query did not name a plate")
            sys.stdout.write(format_verdict(evaluation.verdict))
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
