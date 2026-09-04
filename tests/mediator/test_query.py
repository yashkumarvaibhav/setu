"""The `§10.1` global query object (`SETU-0028`, `§7`, `§10.5`, `§23`).

Four claims, each against a case that would otherwise pass review:

* the four demonstrable queries of `§10.5` are expressible and stored as fixtures;
* an unknown relation or attribute is rejected with a message that names it;
* the object round-trips through JSON, so a `§19.3` trace can show the query that
  was actually run;
* `:asof` is present on every query, defaulted to the corpus instant, never to
  wall-clock time — and natural language is not parsed (`§22`, `§23`).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from match.global_schema import GLOBAL_RELATIONS, VRN
from mediator.query import (
    DEFAULT_ASOF,
    DEMONSTRABLE,
    Q1_VEHICLE_360,
    Q1_VRN,
    Q2_UNINSURED_SIGHTED,
    Q3_ADVERSE_ON_ROAD,
    Q4_OWNER_FLEET,
    Q4_VRN_A,
    Q4_VRN_B,
    SIGHTING_WINDOW_START,
    EquiJoin,
    GlobalEquality,
    GlobalMembership,
    GlobalQuery,
    GlobalRange,
    QualifiedRef,
    QueryParseError,
    parse_query,
)
from sources.generator.build import WINDOW_START
from sources.generator.catalog import (
    ASOF,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    SIGHTING_DAYS,
)

QUERY_SRC = Path(__file__).resolve().parents[2] / "src" / "mediator" / "query.py"


def _ref(relation: str, attribute: str) -> QualifiedRef:
    return QualifiedRef(relation=relation, attribute=attribute)


def _vrn_join(left: str, right: str) -> EquiJoin:
    return EquiJoin(left=_ref(left, VRN), right=_ref(right, VRN))


# ── The four §10.5 queries ──────────────────────────────────────────────────────────────


class TestDemonstrableQueries:
    def test_all_four_are_stored_as_fixtures(self) -> None:
        assert tuple(q.label for q in DEMONSTRABLE) == ("Q1", "Q2", "Q3", "Q4")
        assert DEMONSTRABLE == (
            Q1_VEHICLE_360,
            Q2_UNINSURED_SIGHTED,
            Q3_ADVERSE_ON_ROAD,
            Q4_OWNER_FLEET,
        )

    def test_q1_is_vehicle_360_over_all_seven_relations(self) -> None:
        """Q1 — Vehicle 360 by plate. All seven relations, five sources."""
        assert set(Q1_VEHICLE_360.relations) == set(GLOBAL_RELATIONS)
        assert Q1_VEHICLE_360.relations[0] == "Vehicle"
        assert Q1_VEHICLE_360.predicates == (
            GlobalEquality(attribute=_ref("Vehicle", VRN), value=FIXTURE_CLEAN_INSURED),
        )
        assert Q1_VRN == FIXTURE_CLEAN_INSURED
        assert Q1_VEHICLE_360.asof == ASOF

    def test_q2_is_sighting_joined_to_cover_in_the_corpus_window(self) -> None:
        """Q2 — Uninsured sighted in a window. Touches two sources; `§18` aggregates it."""
        assert Q2_UNINSURED_SIGHTED.relation_set == {"Sighting", "InsuranceCover"}
        assert Q2_UNINSURED_SIGHTED.mentions("InsuranceCover")
        window = Q2_UNINSURED_SIGHTED.predicates[0]
        assert isinstance(window, GlobalRange)
        assert window.attribute.qualified == "Sighting.seen_at"
        assert window.lower == f"{WINDOW_START.isoformat()}T00:00:00Z"
        assert window.upper == f"{ASOF.isoformat()}T23:59:59Z"
        assert SIGHTING_WINDOW_START == WINDOW_START
        assert SIGHTING_DAYS == 60

    def test_q3_prunes_insurance(self) -> None:
        """Q3 — Adverse ⋈ Sighting. No insurance source involved — proves pruning."""
        assert Q3_ADVERSE_ON_ROAD.relation_set == {"Adverse", "Sighting"}
        assert not Q3_ADVERSE_ON_ROAD.mentions("InsuranceCover")
        assert all(
            "InsuranceCover" not in (j.left.relation, j.right.relation)
            for j in Q3_ADVERSE_ON_ROAD.joins
        )

    def test_q4_starts_from_owner_and_names_the_dual_owner_fleet(self) -> None:
        """Q4 — Owner's fleet standing. Starts from an owner, fans out."""
        assert Q4_OWNER_FLEET.relations[0] == "Owner"
        assert set(Q4_OWNER_FLEET.relations) == set(GLOBAL_RELATIONS)
        membership = Q4_OWNER_FLEET.predicates[0]
        assert isinstance(membership, GlobalMembership)
        assert set(membership.values) == {
            FIXTURE_OWNER_WITH_TWO_VEHICLES,
            FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
        }
        assert {Q4_VRN_A, Q4_VRN_B} == {
            FIXTURE_OWNER_WITH_TWO_VEHICLES,
            FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
        }


# ── Schema validation ───────────────────────────────────────────────────────────────────


class TestUnknownNamesAreRejectedByName:
    def test_unknown_relation_is_named(self) -> None:
        with pytest.raises(ValidationError, match="unknown relation 'Spaceship'"):
            GlobalQuery(relations=("Spaceship",))

    def test_unknown_attribute_is_named(self) -> None:
        with pytest.raises(ValidationError, match=r"unknown attribute Vehicle\.colour"):
            GlobalQuery(
                relations=("Vehicle",),
                projections=(_ref("Vehicle", "colour"),),
            )

    def test_attribute_on_the_wrong_relation_is_named(self) -> None:
        with pytest.raises(ValidationError, match=r"unknown attribute Vehicle\.policy_no"):
            GlobalQuery(
                relations=("Vehicle",),
                predicates=(
                    GlobalEquality(attribute=_ref("Vehicle", "policy_no"), value="P1"),
                ),
            )

    def test_a_relation_not_in_the_query_is_named(self) -> None:
        with pytest.raises(ValidationError, match="InsuranceCover"):
            GlobalQuery(
                relations=("Adverse", "Sighting"),
                joins=(_vrn_join("Adverse", "Sighting"),),
                predicates=(
                    GlobalEquality(
                        attribute=_ref("InsuranceCover", "cover_status"),
                        value="ACTIVE",
                    ),
                ),
            )


class TestQueryShape:
    def test_a_cartesian_product_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="cartesian"):
            GlobalQuery(relations=("Vehicle", "Owner"))

    def test_a_disconnected_relation_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="connect"):
            GlobalQuery(
                relations=("Vehicle", "Owner", "InsuranceCover"),
                joins=(_vrn_join("Vehicle", "Owner"),),
            )

    def test_duplicate_relations_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="duplicate relation 'Vehicle'"):
            GlobalQuery(relations=("Vehicle", "Vehicle"))

    def test_two_predicates_on_the_same_attribute_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="same attribute"):
            GlobalQuery(
                relations=("Vehicle",),
                predicates=(
                    GlobalEquality(attribute=_ref("Vehicle", VRN), value="ZZ0AAA0001"),
                    GlobalEquality(attribute=_ref("Vehicle", VRN), value="ZZ0AAA0002"),
                ),
            )

    def test_sql_cannot_be_smuggled_in(self) -> None:
        assert "sql" not in GlobalQuery.model_fields
        with pytest.raises(ValidationError):
            GlobalQuery.model_validate(
                {"relations": ["Vehicle"], "sql": "SELECT * FROM Vehicle"}
            )

    def test_a_single_relation_query_needs_no_join(self) -> None:
        query = GlobalQuery(relations=("Vehicle",))
        assert query.joins == ()
        assert query.asof == DEFAULT_ASOF


# ── :asof ───────────────────────────────────────────────────────────────────────────────


class TestAsofIsRequiredAndNeverWallClock:
    def test_the_default_is_the_corpus_instant(self) -> None:
        assert DEFAULT_ASOF == ASOF == date(2026, 9, 3)
        omitted = GlobalQuery(relations=("Vehicle",))
        assert omitted.asof == DEFAULT_ASOF

    def test_null_asof_is_rejected_rather_than_defaulted_to_now(self) -> None:
        with pytest.raises(ValidationError):
            GlobalQuery.model_validate({"relations": ["Vehicle"], "asof": None})

    def test_every_demonstrable_query_carries_asof(self) -> None:
        for query in DEMONSTRABLE:
            assert query.asof == DEFAULT_ASOF
            dumped = query.model_dump(mode="json")
            assert dumped["asof"] == "2026-09-03"

    def test_the_module_does_not_read_the_wall_clock(self) -> None:
        source = QUERY_SRC.read_text(encoding="utf-8")
        assert "date.today" not in source
        assert "datetime.now" not in source
        assert "utcnow" not in source


# ── Serialization and the §23 seam ──────────────────────────────────────────────────────


class TestRoundTripAndParse:
    @pytest.mark.parametrize("query", DEMONSTRABLE, ids=lambda q: q.label)
    def test_each_demonstrable_query_round_trips_through_json(
        self, query: GlobalQuery
    ) -> None:
        restored = GlobalQuery.model_validate_json(query.model_dump_json())
        assert restored == query

    def test_parse_query_accepts_json_and_mappings(self) -> None:
        as_json = Q1_VEHICLE_360.model_dump_json()
        assert parse_query(as_json) == Q1_VEHICLE_360
        assert parse_query(Q1_VEHICLE_360.model_dump(mode="json")) == Q1_VEHICLE_360
        assert parse_query(Q1_VEHICLE_360) is Q1_VEHICLE_360

    def test_natural_language_is_not_parsed(self) -> None:
        """`§23`: Part C will parse *into* this object. This parser does not."""
        with pytest.raises(QueryParseError, match="natural-language"):
            parse_query("show me uninsured vehicles sighted this week")

    def test_sighting_window_follows_the_corpus_span(self) -> None:
        assert date(2026, 7, 6) == SIGHTING_WINDOW_START
        assert WINDOW_START == SIGHTING_WINDOW_START
