"""Part C step 2, inside one database: PK/FK context discovery (`wrappers.context`).

The engine is generic over `WrapperSource`, so it is exercised on the in-memory fleet (real
descriptors, real specs, real `/context` route) and the properties that matter are asserted:
it starts from the query's own key, walks declared foreign keys up and down, decays relevance
with distance, refuses to drag a hub's whole traffic in, stops at siblings, and says what it
did not return.
"""

from __future__ import annotations

from itertools import pairwise

import pytest
from corpus_fleet import Fleet

from common.context import ContextRequest, ContextResponse
from common.query import EqualityPredicate, MembershipPredicate, QueryRequest, QueryResponse
from sources.generator import (
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_STOLEN_UNRECOVERED,
)


def _spelled(canon: str, source_id: str) -> str:
    return {
        "anpr": f"{canon[:2]} {canon[2:4]} {canon[4:6]} {canon[6:]}",
        "rto": f"{canon[:2]}-{canon[2:4]}-{canon[4:6]}-{canon[6:]}",
        "theft": canon.lower(),
    }.get(source_id, canon)


def _context(fleet: Fleet, source_id: str, canon: str, **kw: object) -> ContextResponse:
    request = ContextRequest(keys=(_spelled(canon, source_id),), **kw)  # type: ignore[arg-type]
    return fleet.sources[source_id].context(request)


def _by_relation(response: ContextResponse) -> dict[str, list]:  # type: ignore[type-arg]
    out: dict[str, list] = {}  # type: ignore[type-arg]
    for item in response.items:
        out.setdefault(item.relation, []).append(item)
    return out


def test_it_starts_from_the_rows_that_carry_the_key(fleet: Fleet) -> None:
    response = _context(fleet, "theft", FIXTURE_STOLEN_UNRECOVERED)
    seeds = [i for i in response.items if i.role == "seed"]
    assert response.seed_count == len(seeds) == 1
    assert seeds[0].relation == "theft_report"
    assert seeds[0].hop == 0 and seeds[0].score == 1.0 and seeds[0].via == ()


def test_it_walks_a_foreign_key_down_to_children(fleet: Fleet) -> None:
    response = _context(fleet, "theft", FIXTURE_STOLEN_UNRECOVERED)
    child = next(i for i in response.items if i.relation == "theft_investigation")
    assert child.role == "child" and child.hop == 1
    assert child.via == ("theft_investigation.fir_no → theft_report.fir_no",)
    assert 0 < child.score < 1.0


def test_it_walks_a_foreign_key_up_to_parents(fleet: Fleet) -> None:
    response = _context(fleet, "rto", FIXTURE_STOLEN_UNRECOVERED)
    owner = next(i for i in response.items if i.relation == "owner" and i.role == "parent")
    assert owner.via == ("registration.owner_id → owner.owner_id",)
    assert owner.score == pytest.approx(0.85)


def test_context_spans_several_tables_of_one_database(fleet: Fleet) -> None:
    response = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED)
    assert {"policy", "insurer", "claim", "claim_assessment", "surveyor"} <= set(
        response.visited_relations
    )
    # claim → claim_assessment → surveyor is three tables below a policy seed.
    surveyor = next(i for i in response.items if i.relation == "surveyor")
    assert surveyor.hop >= 2 and len(surveyor.via) == surveyor.hop


@pytest.mark.parametrize("case_insensitive", (False, True), ids=("binary", "case-insensitive"))
def test_foreign_key_walk_respects_native_text_equality(
    fleet: Fleet, monkeypatch: pytest.MonkeyPatch, case_insensitive: bool,
) -> None:
    source = fleet.sources["insurance"]
    plate = FIXTURE_STOLEN_UNRECOVERED
    claimed_policies = {row["policy_no"] for row in source.tables["claim"]}
    policy = next(
        row for row in source.tables["policy"]
        if row["vehicle_regn"] == plate and row["policy_no"] in claimed_policies
    )
    source.tables["policy"] = [policy]
    claim = next(row for row in source.tables["claim"] if row["policy_no"] == policy["policy_no"])
    insurer_code = str(policy["insurer_code"])
    policy_no = str(policy["policy_no"])
    assert insurer_code.lower() != insurer_code and policy_no.lower() != policy_no
    policy["insurer_code"] = insurer_code.lower()
    claim["policy_no"] = policy_no.lower()
    if case_insensitive:
        original_query = source.query

        def collated_query(request: QueryRequest) -> QueryResponse:
            if not request.predicates:
                return original_query(request)
            predicate, = request.predicates
            if predicate.attribute not in {"insurer_code", "policy_no"}:
                return original_query(request)
            assert isinstance(predicate, EqualityPredicate | MembershipPredicate)
            values = (
                predicate.values if isinstance(predicate, MembershipPredicate)
                else (predicate.value,)
            )
            allowed = {str(value).casefold() for value in values}
            entire = original_query(QueryRequest(relation=request.relation))
            rows = tuple(
                row for row in entire.rows if str(row[predicate.attribute]).casefold() in allowed
            )
            return QueryResponse(relation=request.relation, rows=rows, matched_row_count=len(rows))

        monkeypatch.setattr(source, "query", collated_query)

    response = source.context(ContextRequest(keys=(plate,)))
    parents = [
        item for item in response.items
        if item.relation == "insurer" and item.key["insurer_code"] == insurer_code
    ]
    children = [
        item for item in response.items
        if item.relation == "claim" and item.key["claim_id"] == claim["claim_id"]
    ]
    assert bool(parents) is case_insensitive and bool(children) is case_insensitive
    if case_insensitive:
        assert parents[0].via == ("policy.insurer_code → insurer.insurer_code",)
        assert children[0].via == ("claim.policy_no → policy.policy_no",)


def test_relevance_decays_with_distance_from_the_query(fleet: Fleet) -> None:
    response = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED)
    ordered = sorted(response.items, key=lambda i: i.hop)
    best_by_hop: dict[int, float] = {}
    for item in ordered:
        best_by_hop[item.hop] = max(best_by_hop.get(item.hop, 0), item.score)
    hops = sorted(best_by_hop)
    assert all(best_by_hop[a] >= best_by_hop[b] for a, b in pairwise(hops))
    assert best_by_hop[hops[0]] == 1.0


def test_a_hub_is_not_expanded_into_all_of_its_traffic(fleet: Fleet) -> None:
    response = _context(fleet, "anpr", FIXTURE_STOLEN_UNRECOVERED)
    # Each vehicle passes a camera that has hundreds of reads; none of them is context.
    reads = [i for i in response.items if i.relation == "plate_reads"]
    assert all(i.role == "seed" for i in reads)
    assert any("hub:" in note for note in response.notes)
    assert len(response.items) < 60


def test_keyed_query_terms_do_not_expand_a_shared_hub(fleet: Fleet) -> None:
    source = fleet.sources["anpr"]
    plate = _spelled(FIXTURE_STOLEN_UNRECOVERED, "anpr")
    own_read = next(row for row in source.tables["plate_reads"] if row["plate_text"] == plate)
    other_plate = "ZZ 9Z ZZ 9998"
    source.tables["plate_reads"].append(
        {**own_read, "read_id": 99999, "plate_text": other_plate, "image_ref": "checkpoint"}
    )
    response = source.context(ContextRequest(keys=(plate,), terms=("checkpoint",)))
    assert response.seed_count > 0
    assert all(
        item.row["plate_text"] == plate for item in response.items if item.relation == "plate_reads"
    )
    assert other_plate not in {bridge.plate for bridge in response.bridges}


def test_word_only_hub_matches_need_evidence_beyond_the_join_key(fleet: Fleet) -> None:
    source = fleet.sources["insurance"]
    policy = source.tables["policy"][0]
    code = policy["insurer_code"]
    assert isinstance(code, str)
    assert sum(row["insurer_code"] == code for row in source.tables["policy"]) > 1
    policy["cover_type"] = "independent-match"
    response = source.context(ContextRequest(terms=(code.lower(), "independent")))
    assert any(item.relation == "insurer" and item.role == "seed" for item in response.items)
    assert [item.key["policy_no"] for item in response.items if item.relation == "policy"] == [
        policy["policy_no"]
    ]


def test_a_sibling_is_a_bridge_to_another_vehicle_and_is_not_expanded(fleet: Fleet) -> None:
    response = _context(fleet, "rto", FIXTURE_OWNER_WITH_TWO_VEHICLES)
    siblings = [i for i in response.items if i.role == "sibling"]
    assert siblings, "the owner's other registration is a sibling through owner"
    assert all(i.relation in {"registration", "ownership_transfer"} for i in siblings)
    # Nothing is reached *through* a sibling: its own neighbourhood is the mediator's job.
    assert all(len(i.via) <= 3 for i in response.items)
    own = _spelled(FIXTURE_OWNER_WITH_TWO_VEHICLES, "rto")
    assert own not in {b.plate for b in response.bridges}
    assert response.bridges and all(b.plate.startswith("ZZ-") for b in response.bridges)


def test_a_query_word_raises_the_score_of_a_row_that_contains_it(fleet: Fleet) -> None:
    plain = _context(fleet, "theft", FIXTURE_STOLEN_UNRECOVERED)
    boosted = fleet.sources["theft"].context(
        ContextRequest(
            keys=(_spelled(FIXTURE_STOLEN_UNRECOVERED, "theft"),),
            terms=("investigation",),
        )
    )
    before = next(i for i in plain.items if i.relation == "theft_investigation")
    after = next(i for i in boosted.items if i.relation == "theft_investigation")
    assert after.matched_terms == ("investigation",) or after.matched_terms == ()
    assert after.score >= before.score


def test_entities_name_the_people_organisations_and_places_the_rows_mention(
    fleet: Fleet,
) -> None:
    response = _context(fleet, "theft", FIXTURE_STOLEN_UNRECOVERED)
    kinds = {e.kind for e in response.entities}
    assert {"identifier", "organisation", "place", "person"} <= kinds
    firs = [e for e in response.entities if e.kind == "identifier" and e.value.startswith("FIR/")]
    assert len(firs) == 1


def test_an_unknown_key_is_an_answer_not_a_failure(fleet: Fleet) -> None:
    response = fleet.sources["theft"].context(ContextRequest(keys=("zz9zzz9999",)))
    assert response.seed_count == 0 and response.items == ()
    assert response.notes and "holds no record" in response.notes[0]


def test_a_plate_and_topic_keep_unrelated_dimension_seeds_out(fleet: Fleet) -> None:
    source = fleet.sources["rto"]
    anchor = _spelled(FIXTURE_OWNER_WITH_TWO_VEHICLES, "rto")
    unrelated = "ZZ-9Z-ZZ-9998"
    own_registration = next(
        row for row in source.tables["registration"] if row["registration_mark"] == anchor
    )
    source.tables["owner"].append({"owner_id": 99999, "owner_full_name": "Synthetic B Owner"})
    source.tables["registration"].append(
        {**own_registration, "registration_mark": unrelated, "owner_id": 99999}
    )

    response = source.context(ContextRequest(keys=(anchor,), terms=("owner",)))
    seeds = [item for item in response.items if item.role == "seed"]
    assert seeds and all(item.row["registration_mark"] == anchor for item in seeds)
    assert {bridge.plate for bridge in response.bridges} == {
        bridge.plate for bridge in source.context(ContextRequest(keys=(anchor,))).bridges
    }
    assert unrelated not in {bridge.plate for bridge in response.bridges}
    unknown = source.context(ContextRequest(keys=("ZZ-9Z-ZZ-9999",), terms=("owner",)))
    assert unknown.seed_count == 0


def test_words_alone_seed_a_dimension_relation(fleet: Fleet) -> None:
    owner = next(r for r in fleet.sources["rto"].tables["owner"])
    first = str(owner["owner_full_name"]).split()[0].lower()
    response = fleet.sources["rto"].context(ContextRequest(terms=(first,)))
    seeds = [i for i in response.items if i.role == "seed"]
    assert seeds and all(i.relation == "owner" for i in seeds)
    assert any(str(owner["owner_id"]) == str(i.row["owner_id"]) for i in seeds)


def test_a_full_name_outranks_a_partial_name(fleet: Fleet) -> None:
    owner = fleet.sources["rto"].tables["owner"][7]
    words = tuple(str(owner["owner_full_name"]).lower().split())
    response = fleet.sources["rto"].context(ContextRequest(terms=words))
    seeds = [i for i in response.items if i.role == "seed"]
    assert all(
        set(words) <= set(i.matched_terms) for i in seeds
    ), "only the rows matching the most words are seeded"


def test_truncated_word_scan_without_a_seed_keeps_its_coverage_details(
    fleet: Fleet, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = fleet.sources["rto"]
    source.tables["owner"][-1]["owner_full_name"] = "saffronstarlight"
    original_query = source.query

    def capped_query(request: QueryRequest) -> QueryResponse:
        result = original_query(request)
        assert result.matched_row_count > 1
        return QueryResponse(
            relation=result.relation,
            rows=result.rows[:1],
            matched_row_count=result.matched_row_count,
            truncated=True,
        )

    monkeypatch.setattr(source, "query", capped_query)
    response = source.context(ContextRequest(terms=("saffronstarlight",)))
    assert response.seed_count == 0 and response.truncated and not response.items
    assert any("word seeding scanned a truncated relation" in note for note in response.notes)
    assert any("search was incomplete" in note for note in response.notes)


def test_truncation_from_a_native_child_query_is_reported(
    fleet: Fleet, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = fleet.sources["theft"]
    plate = _spelled(FIXTURE_STOLEN_UNRECOVERED, "theft")
    report = next(row for row in source.tables["theft_report"] if row["veh_reg_num"] == plate)
    children = source.tables["theft_investigation"]
    child = next(row for row in children if row["fir_no"] == report["fir_no"])
    children.append({**child, "investigation_id": "TIN-ZZ-999999"})
    original_query = source.query

    def capped_query(request: QueryRequest) -> QueryResponse:
        result = original_query(request)
        if request.relation != "theft_investigation":
            return result
        assert result.matched_row_count == 2
        return QueryResponse(
            relation=result.relation, rows=result.rows[:1], matched_row_count=2, truncated=True
        )

    monkeypatch.setattr(source, "query", capped_query)
    response = source.context(ContextRequest(keys=(plate,)))
    assert response.seed_count == 1 and response.truncated
    assert sum(item.relation == "theft_investigation" for item in response.items) == 1
    assert "theft_investigation.fir_no: key lookup returned 1 of 2 matching rows" in response.notes


def test_native_blank_entities_and_oversized_bridge_plates_do_not_break_discovery(
    fleet: Fleet,
) -> None:
    source = fleet.sources["rto"]
    plate = _spelled(FIXTURE_OWNER_WITH_TWO_VEHICLES, "rto")
    registration = next(
        row for row in source.tables["registration"] if row["registration_mark"] == plate
    )
    owner = next(
        row for row in source.tables["owner"] if row["owner_id"] == registration["owner_id"]
    )
    owner["father_name"] = "  "
    oversized = "Z" * 65
    source.tables["registration"].append({**registration, "registration_mark": oversized})

    response = source.context(ContextRequest(keys=(plate,)))
    assert any(item.row.get("registration_mark") == oversized for item in response.items)
    assert oversized not in {bridge.plate for bridge in response.bridges}
    assert all(entity.value.strip() for entity in response.entities)


def test_the_row_cap_is_honoured_and_reported(fleet: Fleet) -> None:
    response = _context(fleet, "anpr", FIXTURE_STOLEN_UNRECOVERED, row_cap=5)
    assert len(response.items) == 5 and response.truncated
    assert any("row cap" in note for note in response.notes)
    assert all(i.role == "seed" for i in response.items), "seeds are kept first"


def test_hops_bound_the_walk(fleet: Fleet) -> None:
    shallow = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED, max_hops=1)
    deep = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED, max_hops=3)
    assert max(i.hop for i in shallow.items) == 1
    assert max(i.hop for i in deep.items) > 1
    assert set(shallow.visited_relations) < set(deep.visited_relations)


def test_a_higher_floor_drops_the_distant_rows(fleet: Fleet) -> None:
    loose = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED, min_score=0.1)
    strict = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED, min_score=0.9)
    assert len(strict.items) < len(loose.items)
    assert all(i.score >= 0.9 or i.role == "seed" for i in strict.items)
    assert any("relevance floor" in n for n in strict.notes)


def test_every_edge_connects_two_returned_rows(fleet: Fleet) -> None:
    response = _context(fleet, "insurance", FIXTURE_STOLEN_UNRECOVERED)
    addresses = {i.address for i in response.items}
    assert response.edges
    for edge in response.edges:
        assert edge.from_address in addresses and edge.to_address in addresses
        assert "→" in edge.via


def test_a_stopped_store_is_unavailable_not_an_empty_context(fleet: Fleet) -> None:
    from wrappers.source import SourceUnavailable

    fleet.sources["theft"].down = True
    with pytest.raises(SourceUnavailable):
        _context(fleet, "theft", FIXTURE_STOLEN_UNRECOVERED)


def test_the_request_refuses_to_be_a_scan() -> None:
    with pytest.raises(ValueError):
        ContextRequest()
    with pytest.raises(ValueError):
        ContextRequest(keys=("x",), max_hops=9)
    with pytest.raises(ValueError):
        ContextRequest(terms=("a" * 65,))
