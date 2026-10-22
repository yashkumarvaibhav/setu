"""GAV unfolding and predicate inversion (`SETU-0029`, `§10.2`, `D-005`, `D-012`).

Six claims, each against a case that would otherwise pass review:

* a `vrn` predicate becomes five different source-side literals, each matching the
  wrapper's declared plate format;
* unfolding all seven global relations asks exactly the sources those views name;
* the trace names each unfolding step and each inverted literal;
* an un-invertible predicate is refused, never dropped into an unrestricted fetch;
* a plate that is not exactly resolvable is routed to `§12.1`, never inverted into
  five exact literals;
* inversion reads formats from descriptors — changing a declared format changes the
  literal.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from common.query import MAX_IN_VALUES, EqualityPredicate, MembershipPredicate, QueryRequest
from common.vocabulary import PlateFormat
from mediator.query import (
    Q1_VEHICLE_360,
    Q2_UNINSURED_SIGHTED,
    Q3_ADVERSE_ON_ROAD,
    Q4_OWNER_FLEET,
    GlobalEquality,
    GlobalMembership,
    GlobalQuery,
    QualifiedRef,
)
from mediator.reformulate import (
    NeedsIdentityResolution,
    UnfoldResult,
    UnpushablePredicate,
    q1_for_vrn,
    reformulate,
    render_plate,
)
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
DEMO = "DL8CAB1234"
DESCRIPTORS = {
    "anpr": ANPR,
    "insurance": INSURANCE,
    "morth": MORTH,
    "rto": RTO,
    "theft": THEFT,
}


def _eq(result: UnfoldResult, source: str, relation: str, attribute: str) -> object:
    for item in result.subqueries:
        if item.source_id == source and item.request.relation == relation:
            for pred in item.request.predicates:
                if isinstance(pred, EqualityPredicate) and pred.attribute == attribute:
                    return pred.value
    raise AssertionError(f"no {source}.{relation}.{attribute} equality")


class TestPlateInversion:
    @pytest.mark.parametrize(("plate", "grouped"), [
        ("MH12A1234", "MH 12 A 1234"),
        ("MH1A1234", "MH 1 A 1234"),
        ("MH1AB1234", "MH 1 AB 1234"),
        ("UP16ABC1234", "UP 16 ABC 1234"),
        ("DL8CAB1234", "DL 8C AB 1234"),
        ("RJ14CV0002", "RJ 14 CV 0002"),
        ("22BH1234AB", "22 BH 1234 AB"),
        ("22BH1234A", "22 BH 1234 A"),
        ("ZZ0AAA0001", "ZZ 0A AA 0001"),
    ])
    def test_common_plate_shapes_invert_for_every_source(self, plate: str, grouped: str):
        from mediator.resolve import is_exact_identity

        assert is_exact_identity(plate)
        assert render_plate(plate, PlateFormat.SPACED_UPPER) == grouped
        assert render_plate(plate, PlateFormat.HYPHENATED_UPPER) == grouped.replace(" ", "-")
        assert render_plate(plate, PlateFormat.COMPACT_UPPER) == plate
        assert render_plate(plate, PlateFormat.COMPACT_LOWER) == plate.lower()
        result = reformulate(q1_for_vrn(plate), DESCRIPTORS)
        assert result.source_ids == {"anpr", "insurance", "rto", "theft", "morth"}

    def test_numeric_rto_code_queries_grouped_and_compact_native_spellings(self) -> None:
        result = reformulate(q1_for_vrn("RJ14CV0002"), DESCRIPTORS)
        assert render_plate("RJ14CV0002", PlateFormat.HYPHENATED_UPPER) == "RJ-14-CV-0002"
        for subquery in result.subqueries:
            for pred in subquery.request.predicates:
                if isinstance(pred, MembershipPredicate):
                    assert set(pred.values) == {
                        "RJ14CV0002", "rj14cv0002", "RJ 14 CV 0002", "RJ-14-CV-0002"
                    }

    def test_numeric_rto_trace_lists_spellings_readably(self) -> None:
        result = reformulate(q1_for_vrn("RJ14CV0002"), DESCRIPTORS)
        literals = {step.inverted_literal for step in result.trace if step.inverted_literal}
        assert "RJ 14 CV 0002, RJ14CV0002, RJ-14-CV-0002, rj14cv0002" in literals
        assert not any("(" in literal or "'" in literal for literal in literals)

    @pytest.mark.parametrize(("prefix", "suffix"), [
        ("RJ14CV", ""), ("MH12A", ""), ("MH1A", ""), ("UP16ABC", ""), ("22BH", "AB"),
    ])
    def test_common_shape_membership_is_batched_without_losing_identities(self, prefix, suffix):
        plates = tuple(f"{prefix}{n:04d}{suffix}" for n in range(MAX_IN_VALUES))
        query = q1_for_vrn(plates[0])
        predicate = query.predicates[0]
        query = query.model_copy(update={"predicates": (
            GlobalMembership(attribute=predicate.attribute, values=plates),
        )})
        result = reformulate(query, DESCRIPTORS)
        rto = [s for s in result.subqueries if s.source_id == "rto"
               and s.request.relation == "registration"]
        assert len(rto) == 4
        literals = set()
        for subquery in rto:
            member = subquery.request.predicates[0]
            assert isinstance(member, MembershipPredicate)
            assert len(member.values) <= MAX_IN_VALUES
            literals.update(member.values)
        assert set(plates) <= literals
        assert {render_plate(plate, PlateFormat.HYPHENATED_UPPER) for plate in plates} <= literals

    def test_the_design_example_has_five_spellings(self) -> None:
        assert render_plate(DEMO, PlateFormat.SPACED_UPPER) == "DL 8C AB 1234"
        assert render_plate(DEMO, PlateFormat.HYPHENATED_UPPER) == "DL-8C-AB-1234"
        assert render_plate(DEMO, PlateFormat.COMPACT_UPPER) == "DL8CAB1234"
        assert render_plate(DEMO, PlateFormat.COMPACT_LOWER) == "dl8cab1234"

    def test_q1_produces_five_source_literals_from_descriptors(self) -> None:
        result = reformulate(q1_for_vrn(DEMO), DESCRIPTORS)
        assert result.source_ids == {"anpr", "insurance", "rto", "theft", "morth"}
        assert _eq(result, "anpr", "plate_reads", "plate_text") == "DL 8C AB 1234"
        assert _eq(result, "theft", "theft_report", "veh_reg_num") == "dl8cab1234"
        assert _eq(result, "rto", "registration", "registration_mark") == "DL-8C-AB-1234"
        assert _eq(result, "insurance", "policy", "vehicle_regn") == "DL8CAB1234"
        assert _eq(result, "morth", "enforcement_case", "vehicle_id") == "DL8CAB1234"

    def test_changing_a_declared_format_changes_the_literal(self) -> None:
        tweaked = ANPR.model_copy(
            update={
                "shared_key": ANPR.shared_key.model_copy(
                    update={"plate_format": PlateFormat.COMPACT_LOWER}
                )
            }
        )
        descriptors = {**DESCRIPTORS, "anpr": tweaked}
        result = reformulate(q1_for_vrn(DEMO), descriptors)
        assert _eq(result, "anpr", "plate_reads", "plate_text") == "dl8cab1234"
        original = reformulate(q1_for_vrn(DEMO), DESCRIPTORS)
        assert _eq(original, "anpr", "plate_reads", "plate_text") == "DL 8C AB 1234"


class TestUnfolding:
    def test_q1_asks_every_source_the_seven_views_name(self) -> None:
        result = reformulate(Q1_VEHICLE_360, DESCRIPTORS)
        assert result.source_ids == {"anpr", "insurance", "rto", "theft", "morth"}
        assert all(isinstance(item.request, QueryRequest) for item in result.subqueries)
        assert "sql" not in QueryRequest.model_fields

    def test_q3_prunes_insurance(self) -> None:
        result = reformulate(Q3_ADVERSE_ON_ROAD, DESCRIPTORS)
        assert "insurance" not in result.source_ids
        assert result.source_ids == {"theft", "anpr"}

    def test_q2_touches_anpr_and_insurance(self) -> None:
        result = reformulate(Q2_UNINSURED_SIGHTED, DESCRIPTORS)
        assert result.source_ids == {"anpr", "insurance"}
        captured = None
        for item in result.subqueries:
            if item.source_id == "anpr" and item.request.relation == "plate_reads":
                captured = item.request.predicates
        assert captured
        assert captured[0].attribute == "captured_at"

    def test_q4_inverts_a_fleet_membership(self) -> None:
        result = reformulate(Q4_OWNER_FLEET, DESCRIPTORS)
        assert "rto" in result.source_ids
        found = False
        for item in result.subqueries:
            if item.source_id == "rto" and item.request.relation == "registration":
                pred = item.request.predicates[0]
                assert pred.op == "IN"
                found = True
        assert found

    def test_the_trace_names_unfolding_and_inverted_literals(self) -> None:
        result = reformulate(q1_for_vrn(DEMO), DESCRIPTORS)
        kinds = {step.kind for step in result.trace}
        assert "unfold" in kinds
        assert "invert" in kinds
        literals = {step.inverted_literal for step in result.trace if step.inverted_literal}
        assert "DL 8C AB 1234" in literals
        assert "dl8cab1234" in literals
        assert any("Vehicle" in step.detail for step in result.trace if step.kind == "unfold")


class TestRefusals:
    def test_an_uninvertible_predicate_is_refused(self) -> None:
        query = GlobalQuery(
            relations=("InsuranceCover",),
            predicates=(
                GlobalEquality(
                    attribute=QualifiedRef(relation="InsuranceCover", attribute="cover_status"),
                    value="ACTIVE",
                ),
            ),
        )
        with pytest.raises(UnpushablePredicate, match=r"InsuranceCover\.cover_status"):
            reformulate(query, DESCRIPTORS)

    def test_a_damaged_plate_is_not_inverted_into_five_literals(self) -> None:
        damaged = "DL8CA81234"
        with pytest.raises(NeedsIdentityResolution, match="not exactly resolvable") as caught:
            reformulate(q1_for_vrn(damaged), DESCRIPTORS)
        assert caught.value.plate == damaged

    def test_ocr_spaced_damage_is_routed_the_same_way(self) -> None:
        with pytest.raises(NeedsIdentityResolution):
            reformulate(q1_for_vrn("DL 8C A8 1234"), DESCRIPTORS)


class TestOwnerCheckCli:
    def test_explain_vrn_prints_five_spellings(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.explain", "--vrn", DEMO],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        out = proc.stdout
        assert "DL 8C AB 1234" in out
        assert "dl8cab1234" in out
        assert "DL-8C-AB-1234" in out
        assert "anpr" in out
        assert "theft" in out
        assert "SELECT" not in out
