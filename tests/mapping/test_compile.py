"""GAV compiler (`SETU-0026`, `§9`, `D-011`, `C§6`).

Four claims, each against a case that would otherwise pass review:

* the seven global relations compile from accepted correspondence groups, and
  compilation **names** an unmapped attribute rather than emitting a partial view;
* the artefact is a plan of wrapper requests plus local transforms — the SQL is
  labelled explanatory and is never handed to a database driver;
* `Adverse` is `F30`'s UNION ALL, and theft date conversion is a local transform;
* every compiled view carries the rule ids that produced it (`§15`).
"""

from __future__ import annotations

import ast
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from mapping.compile import (
    EXPLANATORY_HEADER,
    compile_all,
    compile_relation,
    format_view,
)
from mapping.rules import MappingRule
from mapping.transforms import evaluate_cover_status
from mapping.views import GAV_VIEWS
from match.gate import Verdict
from match.global_schema import MEDIATED_SCHEMA, STRUCTURAL_ATTRIBUTES
from match.store import (
    AcceptedMember,
    Correspondence,
    IncompleteMapping,
    ReviewState,
)

APP = Path(__file__).resolve().parents[2]
MAPPING = APP / "src" / "mapping"
DB_DRIVERS = frozenset({"psycopg", "pymysql", "sqlite3", "mariadb", "mysql.connector"})
FIXED = datetime(2026, 9, 4, 18, 0, tzinfo=UTC)


def complete_accepted() -> tuple[AcceptedMember, ...]:
    """One accepted pairing per correspondence-backed rule. A test fixture, not the live store."""
    seen: dict[tuple[str, str, str, str, str], AcceptedMember] = {}
    for view in GAV_VIEWS:
        for rule in view.rules:
            pairing = rule.pairing_key()
            if pairing is None or not rule.requires_accepted:
                continue
            seen[pairing] = AcceptedMember(*pairing)
    return tuple(seen.values())


def _proposed(member: AcceptedMember) -> Correspondence:
    return Correspondence(
        source_id=member.source_id,
        source_relation=member.source_relation,
        source_attribute=member.source_attribute,
        global_relation=member.global_relation,
        global_attribute=member.global_attribute,
        lsim=0.9,
        ssim=0.8,
        isim=0.9,
        wsim=0.88,
        matcher_verdict=Verdict.PROPOSED.value,
        constraint_reasons=(),
        source_samples=(),
        state=ReviewState.PROPOSED,
        actor=None,
        decided_at=None,
    )


def _accepted_row(member: AcceptedMember) -> Correspondence:
    return Correspondence(
        source_id=member.source_id,
        source_relation=member.source_relation,
        source_attribute=member.source_attribute,
        global_relation=member.global_relation,
        global_attribute=member.global_attribute,
        lsim=0.9,
        ssim=0.8,
        isim=0.9,
        wsim=0.88,
        matcher_verdict=Verdict.PROPOSED.value,
        constraint_reasons=(),
        source_samples=(),
        state=ReviewState.ACCEPTED,
        actor="reviewer",
        decided_at=FIXED,
    )


def test_the_catalog_covers_every_global_attribute() -> None:
    needed = {(rel.name, attr.name) for rel in MEDIATED_SCHEMA.relations for attr in rel.attributes}
    covered = {(view.relation, rule.target_attribute) for view in GAV_VIEWS for rule in view.rules}
    assert needed <= covered, f"catalog missing {sorted(needed - covered)}"


def test_all_seven_compile_from_accepted_correspondence_groups() -> None:
    compiled = compile_all(accepted=complete_accepted())
    assert [item.relation for item in compiled] == [view.relation for view in GAV_VIEWS]
    for item in compiled:
        assert item.rule_ids
        assert item.sql.executable is False
        assert item.sql.dialect == "explanatory"
        assert EXPLANATORY_HEADER in item.sql.text


def test_compilation_refuses_an_unmapped_attribute_and_names_it() -> None:
    members = [
        item
        for item in complete_accepted()
        if not (item.global_relation == "Vehicle" and item.global_attribute == "make")
    ]
    with pytest.raises(IncompleteMapping, match=r"Vehicle\.make") as caught:
        compile_relation("Vehicle", accepted=members)
    assert caught.value.relation == "Vehicle"
    assert "make" in caught.value.unmapped


def test_proposed_correspondences_are_invisible_to_the_compiler() -> None:
    """Only ACCEPTED pairings compile (`§8.3`). A PROPOSED make is an unmapped make."""
    rows: list[Correspondence] = []
    for member in complete_accepted():
        if member.global_relation == "Vehicle" and member.global_attribute == "make":
            rows.append(_proposed(member))
        else:
            rows.append(_accepted_row(member))
    with pytest.raises(IncompleteMapping, match=r"Vehicle\.make"):
        compile_relation("Vehicle", accepted=rows)


def test_shared_key_accepted_onto_vehicle_vrn_feeds_adverse_vrn() -> None:
    """Do not invent an Adverse.vrn correspondence the reviewer never accepted."""
    members = [
        item
        for item in complete_accepted()
        if not (item.global_relation == "Adverse" and item.global_attribute == "vrn")
    ]
    members.append(
        AcceptedMember("theft", "theft_report", "veh_reg_num", "Vehicle", "vrn")
    )
    members.append(
        AcceptedMember("theft", "scrappage", "veh_reg_num", "Vehicle", "vrn")
    )
    compiled = compile_relation("Adverse", accepted=members)
    assert compiled.relation == "Adverse"


def test_vehicle_sql_selects_from_rto_registration_only() -> None:
    sql = compile_relation("Vehicle").sql.text
    assert "rto.registration" in sql
    assert "FROM   rto.registration" in sql or "FROM rto.registration" in sql
    assert "insurance" not in sql
    assert "anpr" not in sql
    assert "UNION" not in sql


def test_adverse_is_union_all_of_the_two_theft_relations() -> None:
    compiled = compile_relation("Adverse")
    assert compiled.plan.kind == "union"
    assert {branch.name for branch in compiled.plan.branches} == {"theft_report", "scrappage"}
    sql = compiled.sql.text
    assert "UNION ALL" in sql
    assert "theft.theft_report" in sql
    assert "theft.scrappage" in sql
    theft = next(branch for branch in compiled.plan.branches if branch.name == "theft_report")
    assert any("to_date" in apply.expression for apply in theft.applies)
    assert all("to_date" not in pred for fetch in theft.fetches for pred in fetch.predicates)
    for fetch in theft.fetches:
        request = fetch.as_wrapper_request()
        assert "sql" not in request
        assert request["source_id"] == "theft"
        assert request["relation"] == "theft_report"


def test_cover_status_sql_is_parameterised_not_frozen() -> None:
    jan = compile_relation("InsuranceCover", asof=date(2026, 1, 1))
    sep = compile_relation("InsuranceCover", asof=date(2026, 9, 1))
    assert ":asof" in jan.sql.text
    assert ":asof" in sep.sql.text
    assert jan.sql.text == sep.sql.text
    assert "now()" not in jan.sql.text.lower()
    assert "current_date" not in jan.sql.text.lower()
    assert "2026-01-01" not in jan.sql.text
    assert "2026-09-01" not in jan.sql.text
    before = evaluate_cover_status(
        pol_status="A", start_dt="01-06-2026", end_dt="31-08-2026", asof=date(2026, 1, 1)
    )
    after = evaluate_cover_status(
        pol_status="A", start_dt="01-06-2026", end_dt="31-08-2026", asof=date(2026, 9, 1)
    )
    assert before != after
    assert before == "NOT_STARTED"
    assert after == "EXPIRED"


def test_every_compiled_view_carries_its_rule_ids() -> None:
    for view in GAV_VIEWS:
        compiled = compile_relation(view.relation)
        assert compiled.rule_ids == view.rule_ids
    assert "MR-004" in compile_relation("Vehicle").rule_ids
    assert "MR-001" in compile_relation("Sighting").rule_ids
    assert "MR-011" in compile_relation("InsuranceCover").rule_ids
    assert "MR-012" in compile_relation("InsuranceCover").rule_ids
    assert "MR-030" in compile_relation("Adverse").rule_ids


def test_compiled_sql_is_not_handed_to_a_database_driver() -> None:
    """AST-level: mapping/ names no driver. Value-level: SQL is not executable."""
    compiled = compile_relation("Vehicle")
    assert compiled.sql.executable is False
    for fetch in compiled.plan.all_fetches():
        assert "SELECT" not in fetch.relation
        assert fetch.as_wrapper_request()["relation"] == "registration"
    offenders: list[str] = []
    for path in MAPPING.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module.split(".")[0])
            for name in names:
                if name in DB_DRIVERS:
                    offenders.append(f"{path.name}: {name}")
    assert not offenders, f"mapping/ imported a database driver: {offenders}"


def test_owner_check_cli_emits_union_all_and_parameterised_asof() -> None:
    """The three commands in plan/SETU-0026.md Owner check."""
    adverse = subprocess.run(
        [sys.executable, "-m", "src.mapping.compile", "--show", "Adverse"],
        cwd=APP,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "UNION ALL" in adverse.stdout
    assert "theft_report" in adverse.stdout
    assert "scrappage" in adverse.stdout
    vehicle = subprocess.run(
        [sys.executable, "-m", "src.mapping.compile", "--show", "Vehicle"],
        cwd=APP,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "rto.registration" in vehicle.stdout
    jan = subprocess.run(
        [
            sys.executable, "-m", "src.mapping.compile",
            "--show", "InsuranceCover", "--asof", "2026-01-01",
        ],
        cwd=APP,
        check=True,
        capture_output=True,
        text=True,
    )
    sep = subprocess.run(
        [
            sys.executable, "-m", "src.mapping.compile",
            "--show", "InsuranceCover", "--asof", "2026-09-01",
        ],
        cwd=APP,
        check=True,
        capture_output=True,
        text=True,
    )
    assert ":asof" in jan.stdout
    assert ":asof" in sep.stdout
    # The expression is not frozen to either date; the example line may name them.
    sql_jan = jan.stdout.split("-- plan")[0]
    sql_sep = sep.stdout.split("-- plan")[0]
    assert sql_jan == sql_sep
    assert "now()" not in sql_jan.lower()


def test_format_view_prints_fetches_not_create_view() -> None:
    text = format_view(compile_relation("Vehicle"))
    assert "CREATE VIEW" not in text
    assert "fetch  rto / relation=registration" in text
    assert "apply  MR-005" in text


def test_structural_attributes_are_exactly_the_unpairable_ones() -> None:
    """`STRUCTURAL_ATTRIBUTES` is declared in `match`, which may not import `mapping`.

    Recompute it from the rules so the declaration cannot drift away from them: an
    attribute belongs there when *every* rule feeding it is a constant with no pairing
    key, because then no reviewer action could ever mark it mapped (`§8.3`, `§9.7`).
    """
    by_target: dict[tuple[str, str], list[MappingRule]] = {}
    for view in GAV_VIEWS:
        for rule in view.rules:
            by_target.setdefault((view.relation, rule.target_attribute), []).append(rule)

    unpairable = {
        target
        for target, rules in by_target.items()
        if all(
            not rule.requires_accepted and rule.pairing_key() is None for rule in rules
        )
    }
    assert unpairable == set(STRUCTURAL_ATTRIBUTES)
    # The one we reasoned about, named so a reader sees why the set is not empty.
    assert ("Adverse", "kind") in STRUCTURAL_ATTRIBUTES
