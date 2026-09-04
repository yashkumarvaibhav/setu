"""GAV compiler: correspondences + operational mapping → executable plan (`SETU-0026`).

`D-011`, `§9.3.1`, `C§6`. The output is a tree of wrapper requests plus local
transforms. Pseudo-SQL is emitted alongside, labelled explanatory, and is never
handed to a database driver — the mediator holds no connection (`D-009`), wrappers
accept predicates rather than SQL (`§10.4`), and no dialect spans the five stores.

Compilation refuses a global relation with an unmapped attribute and names it
(`D-010`). The refuse uses `match.store.IncompleteMapping`, the gate SETU-0025
built for this task to read.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Literal

# `python -m src.mapping.compile` puts `app/` on sys.path, not `src/`.
_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mapping.rules import (  # noqa: E402
    FetchSpec,
    GlobalView,
    MappingRule,
    Provenance,
    pairing_label,
)
from mapping.transforms import Normalize, evaluate_cover_status  # noqa: E402
from mapping.views import GAV_VIEWS, view_named  # noqa: E402
from match.global_schema import MEDIATED_SCHEMA  # noqa: E402
from match.store import (  # noqa: E402
    AcceptedMember,
    Correspondence,
    IncompleteMapping,
    ReviewState,
)

EXPLANATORY_HEADER = "-- explanatory pseudo-SQL; not executed (D-011, §9.3.1)"


@dataclass(frozen=True)
class ExplanatorySQL:
    """Relational meaning for a human reader and for `§19.3`. Never executed."""

    text: str
    executable: Literal[False] = False
    dialect: Literal["explanatory"] = "explanatory"


@dataclass(frozen=True)
class Fetch:
    """One `GET /query` the mediator will make. No SQL, no connection string."""

    source_id: str
    relation: str
    alias: str
    predicates: tuple[str, ...]
    join: str | None = None
    on_left: str | None = None
    on_right: str | None = None
    branch: str | None = None

    def as_wrapper_request(self) -> dict[str, object]:
        """The bounded surface `§10.4` allows — relation plus predicate placeholders."""
        return {
            "source_id": self.source_id,
            "relation": self.relation,
            "predicates": list(self.predicates),
        }


@dataclass(frozen=True)
class Apply:
    """A local transform. Runs in the mediator after the wrapper answers."""

    rule_id: str
    target: str
    expression: str
    local: Literal[True] = True


@dataclass(frozen=True)
class PlanBranch:
    name: str
    fetches: tuple[Fetch, ...]
    applies: tuple[Apply, ...]


@dataclass(frozen=True)
class Plan:
    """Executable mapping: wrapper fetches + local applies, optionally UNION ALL."""

    relation: str
    kind: Literal["single", "union"]
    branches: tuple[PlanBranch, ...]
    parameters: tuple[str, ...]
    rule_ids: tuple[str, ...]

    def all_fetches(self) -> tuple[Fetch, ...]:
        return tuple(fetch for branch in self.branches for fetch in branch.fetches)

    def all_applies(self) -> tuple[Apply, ...]:
        return tuple(apply for branch in self.branches for apply in branch.applies)


@dataclass(frozen=True)
class CompiledView:
    """The three Clio artefacts together (`C§6`): rules, plan, explanatory query."""

    relation: str
    plan: Plan
    sql: ExplanatorySQL
    rules: tuple[MappingRule, ...]
    parameters: tuple[str, ...]

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return tuple(rule.rule_id for rule in self.rules)


def _members(
    accepted: Sequence[AcceptedMember] | Sequence[Correspondence],
) -> tuple[AcceptedMember, ...]:
    members: list[AcceptedMember] = []
    for item in accepted:
        if isinstance(item, Correspondence):
            if item.state is ReviewState.ACCEPTED:
                members.append(
                    AcceptedMember(
                        source_id=item.source_id,
                        source_relation=item.source_relation,
                        source_attribute=item.source_attribute,
                        global_relation=item.global_relation,
                        global_attribute=item.global_attribute,
                    )
                )
            continue
        members.append(item)
    return tuple(members)


def _accepted_keys(
    members: Sequence[AcceptedMember],
) -> frozenset[tuple[str, str, str, str, str]]:
    return frozenset(member.key for member in members)


def _satisfied(
    rule: MappingRule, keys: frozenset[tuple[str, str, str, str, str]]
) -> bool:
    if not rule.requires_accepted:
        return True
    pairing = rule.pairing_key()
    if pairing is None:
        return True
    if pairing in keys:
        return True
    # Shared key: a source attribute accepted onto any global `vrn` feeds every
    # relation's `vrn`. The matcher groups the five-way key under `Vehicle.vrn`
    # (`D-010`); requiring `Adverse.vrn` as a distinct pairing would invent a
    # correspondence the reviewer never saw.
    if rule.target_attribute == "vrn":
        source_triple = pairing[:3]
        return any(key[:3] == source_triple and key[4] == "vrn" for key in keys)
    return False


def _bind_provenance(
    rule: MappingRule, members: Sequence[AcceptedMember]
) -> MappingRule:
    pairing = rule.pairing_key()
    accepted_by = None
    accepted_at = None
    if pairing is not None:
        for member in members:
            if member.key == pairing or (
                rule.target_attribute == "vrn"
                and member.key[:3] == pairing[:3]
                and member.global_attribute == "vrn"
            ):
                accepted_by = "accepted-set"
                break
    return replace(
        rule,
        provenance=Provenance(
            correspondence_id=pairing_label(rule),
            accepted_by=accepted_by,
            accepted_at=accepted_at,
        ),
    )


def _catalog_gaps(view: GlobalView) -> tuple[str, ...]:
    covered = {rule.target_attribute for rule in view.rules}
    needed = tuple(
        attribute.name
        for relation in MEDIATED_SCHEMA.relations
        if relation.name == view.relation
        for attribute in relation.attributes
    )
    return tuple(name for name in needed if name not in covered)


def _apply_expression(rule: MappingRule) -> str:
    transform = rule.transform
    source = rule.source_attribute or ""
    if isinstance(transform, Normalize):
        return transform.sql_expr(source)
    described = transform.describe()
    if source:
        return f"{described}({source})"
    return described


def _fetch_from(spec: FetchSpec) -> Fetch:
    predicates = () if spec.key_predicate is None else (spec.key_predicate,)
    return Fetch(
        source_id=spec.source_id,
        relation=spec.relation,
        alias=spec.alias,
        predicates=predicates,
        join=spec.join,
        on_left=spec.on_left,
        on_right=spec.on_right,
        branch=spec.branch,
    )


def _plan_of(view: GlobalView, rules: Sequence[MappingRule]) -> Plan:
    if view.union:
        names = tuple(dict.fromkeys(
            spec.branch for spec in view.fetches if spec.branch is not None
        ))
        branches = tuple(
            PlanBranch(
                name=name,
                fetches=tuple(
                    _fetch_from(spec) for spec in view.fetches if spec.branch == name
                ),
                applies=tuple(
                    Apply(rule.rule_id, rule.target_attribute, _apply_expression(rule))
                    for rule in rules
                    if rule.branch == name
                ),
            )
            for name in names
        )
        kind: Literal["single", "union"] = "union"
    else:
        branches = (
            PlanBranch(
                name=view.relation,
                fetches=tuple(_fetch_from(spec) for spec in view.fetches),
                applies=tuple(
                    Apply(rule.rule_id, rule.target_attribute, _apply_expression(rule))
                    for rule in rules
                ),
            ),
        )
        kind = "single"
    return Plan(
        relation=view.relation,
        kind=kind,
        branches=branches,
        parameters=view.parameters,
        rule_ids=tuple(rule.rule_id for rule in rules),
    )


def compile_relation(
    name: str,
    *,
    accepted: Sequence[AcceptedMember] | Sequence[Correspondence] | None = None,
    asof: date | None = None,
) -> CompiledView:
    """Compile one global relation from the operational catalog.

    `accepted` is the SETU-0025 gate. When provided, every correspondence-backed
    rule must match an `ACCEPTED` pairing; otherwise compilation names the
    unmapped attribute and refuses. When omitted, the catalog still compiles —
    that is `python -m src.mapping.compile --show`, which prints meaning, not
    a claim that review is complete.
    """
    del asof  # Parameter of the view, not of compilation. SQL keeps `:asof`.
    view = view_named(name)
    gaps = _catalog_gaps(view)
    if gaps:
        raise IncompleteMapping(name, gaps)
    bound = view.rules
    if accepted is not None:
        members = _members(accepted)
        keys = _accepted_keys(members)
        missing = tuple(
            dict.fromkeys(
                rule.target_attribute for rule in view.rules if not _satisfied(rule, keys)
            )
        )
        if missing:
            raise IncompleteMapping(name, missing)
        bound = tuple(_bind_provenance(rule, members) for rule in view.rules)
    sql = ExplanatorySQL(text=f"{EXPLANATORY_HEADER}\n{view.sql}")
    return CompiledView(
        relation=name,
        plan=_plan_of(view, bound),
        sql=sql,
        rules=bound,
        parameters=view.parameters,
    )


def compile_all(
    *,
    accepted: Sequence[AcceptedMember] | Sequence[Correspondence] | None = None,
) -> tuple[CompiledView, ...]:
    return tuple(compile_relation(view.relation, accepted=accepted) for view in GAV_VIEWS)


def format_view(compiled: CompiledView) -> str:
    lines = [
        compiled.sql.text,
        "",
        f"-- plan ({compiled.plan.kind})",
    ]
    for branch in compiled.plan.branches:
        if compiled.plan.kind == "union":
            lines.append(f"  branch {branch.name}")
        for fetch in branch.fetches:
            pred = ", ".join(fetch.predicates) if fetch.predicates else "(none)"
            join = f"  join={fetch.join}" if fetch.join else ""
            lines.append(
                f"  fetch  {fetch.source_id} / relation={fetch.relation} / "
                f"predicates=[{pred}]{join}"
            )
        for apply in branch.applies:
            lines.append(f"  apply  {apply.rule_id} {apply.expression} -> {apply.target}")
    if compiled.parameters:
        lines.append(f"-- parameters: {', '.join(':' + p for p in compiled.parameters)}")
    lines.append("-- rules: " + ", ".join(compiled.rule_ids))
    return "\n".join(lines) + "\n"


def _parse_asof(raw: str | None) -> date | None:
    if raw is None:
        return None
    return date.fromisoformat(raw)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.mapping.compile",
        description="Compile a §7 GAV view to an executable plan and explanatory SQL.",
    )
    parser.add_argument("--show", metavar="RELATION", help="compile and print one global relation")
    parser.add_argument("--asof", metavar="YYYY-MM-DD", help="parameter for cover_status (§9.8)")
    parser.add_argument("--list", action="store_true", help="list the seven global relations")
    args = parser.parse_args(argv)

    if args.list or args.show is None:
        for view in GAV_VIEWS:
            extra = f"  params={view.parameters}" if view.parameters else ""
            sys.stdout.write(f"{view.relation}{extra}\n")
        if args.show is None and not args.list:
            sys.stdout.write(
                "pass --show RELATION (Vehicle, Sighting, Owner, "
                "InsuranceCover, Legal, Adverse, Enforcement)\n"
            )
            return 0

    if args.show is None:
        return 0

    compiled = compile_relation(args.show)
    sys.stdout.write(format_view(compiled))
    asof = _parse_asof(args.asof)
    if asof is not None and "asof" in compiled.parameters:
        # Demonstrate that :asof is a parameter — evaluate, do not freeze the SQL.
        example = evaluate_cover_status(
            pol_status="A",
            start_dt="01-06-2026",
            end_dt="31-08-2026",
            asof=asof,
        )
        sys.stdout.write(
            f"\n-- :asof = {asof.isoformat()} (parameter, not substituted into the SQL)\n"
            f"-- example cover_status on a 2026-06-01..2026-08-31 active policy → {example}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
