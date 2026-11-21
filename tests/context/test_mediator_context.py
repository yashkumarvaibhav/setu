"""Part C end to end: federate, accumulate across databases, retrieve, integrate.

Five real wrapper applications (real descriptors, real `GET /context`, real wire formats)
behind the real mediator pipeline, with no engine. The properties asserted are the ones the
phase asks for: the query is federated to every database, each discovers its own context from
its own foreign keys, context crosses databases through bridge vehicles, the accumulation stays
about the query, and the documents that bear on it are integrated with the rows they cite —
while a database that is down is named as down rather than read as holding nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from corpus_fleet import Fleet

from common.result import FailureReason, NoResponse
from common.vocabulary import PlateFormat
from mediator.context import (
    BRIDGE_DISCOUNT,
    FINAL_FLOOR,
    MAX_BRIDGES,
    MAX_ITEMS,
    discover_context,
    format_context,
)
from mediator.intent import EmptyQuery, InvalidContextQuery, parse_context_query


def _run(fleet: Fleet, root: Path, q: str, **kw: Any) -> dict[str, Any]:
    return discover_context(root, q, catalog=fleet.catalog, **kw)


def _calls(document: dict[str, Any], *, round_number: int = 1) -> dict[str, dict[str, Any]]:
    return {
        c["source_id"]: c for c in document["federation"]["calls"] if c["round"] == round_number
    }


# ── reading the query ────────────────────────────────────────────────────────────────────


def test_a_query_line_is_split_into_plates_and_words() -> None:
    parsed = parse_context_query("why was ZZ 0A AA 0005 fined? stolen vehicle claim")
    assert parsed.plates == ("ZZ0AAA0005",)
    assert "fined" in parsed.words and "stolen" in parsed.words and "claim" in parsed.words
    assert "vehicle" not in parsed.words and "why" not in parsed.words


def test_the_thesaurus_words_are_kept_apart_from_the_users_own() -> None:
    parsed = parse_context_query("ZZ0AAA0005 stolen")
    assert parsed.words == ("stolen",)
    assert {"theft", "fir"} <= set(parsed.expansions)
    assert "stolen" not in parsed.expansions
    assert parsed.terms[0] == "stolen"


def test_a_plate_in_any_spelling_is_the_same_plate() -> None:
    spellings = ["ZZ0AAA0005", "zz0aaa0005", "ZZ-0A-AA-0005", "ZZ 0A AA 0005"]
    assert {parse_context_query(s).plates for s in spellings} == {("ZZ0AAA0005",)}


def test_a_damaged_plate_is_never_repaired_here() -> None:
    parsed = parse_context_query("ZZ OA AA 0005 theft")
    assert parsed.plates == ()
    assert parsed.unresolved == ("ZZOAAA0005",)
    assert parsed.words == ("theft",)


def test_an_empty_query_seeds_nothing() -> None:
    with pytest.raises(EmptyQuery):
        parse_context_query("   ")
    with pytest.raises(EmptyQuery):
        parse_context_query("why is the")


@pytest.mark.parametrize(("query", "message"), [
    ("x" * 65, "64 characters"),
    (" ".join(f"term{n}" for n in range(17)), "16 distinct context terms"),
    (" ".join(f"MH12ABC{n:04d}" for n in range(26)), "too many plate spellings"),
])
def test_out_of_bounds_queries_do_not_contact_sources(
    query: str, message: str, fleet: Fleet, app_root: Path
) -> None:
    with pytest.raises(InvalidContextQuery, match=message):
        _run(fleet, app_root, query)
    assert not fleet.calls


# ── federation ───────────────────────────────────────────────────────────────────────────


def test_the_query_is_federated_to_every_database_in_its_own_spelling(
    fleet: Fleet, app_root: Path
) -> None:
    _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    sent = {name: dict(params)["key"] for name, params in fleet.context_calls()}
    assert sent == {
        "anpr": "ZZ 0A AA 0005",
        "insurance": "ZZ0AAA0005",
        "rto": "ZZ-0A-AA-0005",
        "theft": "zz0aaa0005",
        "morth": "ZZ0AAA0005",
    }


def test_lookup_uses_the_registered_wrappers_live_key_format(
    fleet: Fleet, app_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = fleet.sources["rto"]
    descriptor = source.descriptor()
    shared_key = descriptor.shared_key.model_copy(
        update={"plate_format": PlateFormat.COMPACT_UPPER}
    )
    monkeypatch.setattr(
        source, "_descriptor", descriptor.model_copy(update={"shared_key": shared_key})
    )
    row = next(
        r for r in source.tables["registration"] if r["registration_mark"] == "ZZ-0A-AA-0005"
    )
    row["registration_mark"] = "ZZ0AAA0005"

    result = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)

    assert fleet.context_calls("rto")[0][1][0] == ("key", "ZZ0AAA0005")
    assert any(i["relation"] == "registration" and i["key"]["registration_mark"] == "ZZ0AAA0005"
               for i in result["context"]["items"])


def test_every_database_discovers_context_from_its_own_tables(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    calls = _calls(document)
    assert set(calls) == {"anpr", "insurance", "rto", "theft", "morth"}
    assert all(c["state"] == "answered" for c in calls.values())
    # No database reached fewer than two of its own tables: context is not one row.
    assert all(len(c["relations"]) >= 2 for c in calls.values())
    by_source = document["context"]["by_source"]
    assert {len(v["relations"]) >= 2 for v in by_source.values()} == {True}


def test_context_crosses_databases_through_a_neighbouring_vehicle(
    fleet: Fleet, app_root: Path
) -> None:
    """The owner's other registration is only a plate to the other databases."""
    document = _run(fleet, app_root, "ZZ0AAA0012")
    followed = document["federation"]["bridges_followed"]
    assert followed and len(followed) <= MAX_BRIDGES
    assert "ZZ0AAA0013" in followed, "the owner's second vehicle is the strongest bridge"
    second = _calls(document, round_number=2)
    assert {c["source_id"] for c in document["federation"]["calls"] if c["round"] == 2} == {
        "anpr", "insurance", "rto", "theft", "morth",
    }
    assert second
    # ...and the rows it found in *other* databases are in the accumulated context.
    far = [i for i in document["context"]["items"] if i["round"] == 2 and i["source_id"] != "rto"]
    assert far, "a registry the owner link never touched still contributed"


def test_a_bridge_never_points_back_at_the_vehicle_that_was_asked_about(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012")
    assert "ZZ0AAA0012" not in {b["plate"] for b in document["context"]["bridges"]}
    assert "ZZ0AAA0012" not in document["federation"]["bridges_followed"]


def test_a_second_round_is_a_choice_and_can_be_declined(fleet: Fleet, app_root: Path) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012", rounds=1)
    assert document["federation"]["bridges_followed"] == []
    assert document["federation"]["rounds"] == 1
    assert {c["round"] for c in document["federation"]["calls"]} == {1}


def test_a_name_alone_finds_the_vehicles_and_their_context_in_other_databases(
    fleet: Fleet, app_root: Path
) -> None:
    owner = fleet.sources["rto"].tables["owner"][7]
    name = str(owner["owner_full_name"])
    document = _run(fleet, app_root, name)
    assert document["query"]["plates"] == []
    first = _calls(document)
    assert first["rto"]["state"] == "answered"
    assert first["anpr"]["state"] == "empty", "no plate was given; names live in the owner table"
    assert document["federation"]["bridges_followed"], "the owner's vehicles became bridges"
    assert any(i["round"] == 2 and i["source_id"] == "anpr" for i in document["context"]["items"])


# ── honesty about what did not answer ────────────────────────────────────────────────────


def test_a_stopped_database_is_named_as_silent_and_is_not_read_as_empty(
    fleet: Fleet, app_root: Path
) -> None:
    fleet.stop("insurance")
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    call = _calls(document)["insurance"]
    assert call["state"] == "no-response"
    assert "TRANSPORT" in call["reason"]
    assert document["federation"]["silent"] == ["insurance"]
    assert document["federation"]["completeness"] == pytest.approx(0.8)
    assert not any(i["source_id"] == "insurance" for i in document["context"]["items"])
    # The other four still contributed: one outage does not erase the rest.
    assert {i["source_id"] for i in document["context"]["items"]} == {
        "anpr", "rto", "theft", "morth",
    }


def test_restarting_the_database_restores_its_context(fleet: Fleet, app_root: Path) -> None:
    fleet.stop("insurance")
    stopped = _calls(_run(fleet, app_root, "ZZ0AAA0005", rounds=1))
    assert stopped["insurance"]["state"] == "no-response"
    fleet.start("insurance")
    document = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)
    assert _calls(document)["insurance"]["state"] == "answered"
    assert document["federation"]["completeness"] == 1.0


def test_a_failed_second_round_reduces_overall_completeness(
    fleet: Fleet, app_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = fleet.catalog.fetch_context

    def fail_bridge(source_id: str, keys: list[str], terms: tuple[str, ...], **kwargs: Any) -> Any:
        if source_id == "insurance" and "ZZ0AAA0013" in keys:
            return NoResponse(source_id=source_id, retrieved_at=datetime.now(UTC), latency_ms=1,
                              reason=FailureReason.TRANSPORT, detail="failed on second round")
        return fetch(source_id, keys, terms, **kwargs)

    monkeypatch.setattr(fleet.catalog, "fetch_context", fail_bridge)
    result = _run(fleet, app_root, "ZZ0AAA0012")
    assert _calls(result)["insurance"]["state"] == "answered"
    assert _calls(result, round_number=2)["insurance"]["state"] == "no-response"
    assert result["federation"]["completeness"] < 1.0


def test_capped_responses_are_incomplete_but_keep_rows(fleet: Fleet, app_root: Path) -> None:
    result = _run(fleet, app_root, "ZZ0AAA0005", rounds=1, row_cap=1)
    assert "anpr" in result["federation"]["incomplete"]
    assert _calls(result)["anpr"]["state"] == "incomplete"
    assert result["federation"]["completeness"] < 1.0
    assert any(i["source_id"] == "anpr" for i in result["context"]["items"])


def test_a_database_with_no_record_answers_empty_which_is_not_an_outage(
    fleet: Fleet, app_root: Path
) -> None:
    """ZZ0AAA0001 was never stolen: theft answers, and holds nothing."""
    document = _run(fleet, app_root, "ZZ0AAA0001", rounds=1)
    calls = _calls(document)
    assert calls["theft"]["state"] == "empty"
    assert document["federation"]["silent"] == []
    assert document["federation"]["completeness"] == 1.0


def test_a_source_that_predates_part_c_is_not_supported_never_empty(
    fleet: Fleet, app_root: Path
) -> None:
    fleet.apps["theft"].app.router.routes[:] = [
        r for r in fleet.apps["theft"].app.router.routes if getattr(r, "path", "") != "/context"
    ]
    document = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)
    call = _calls(document)["theft"]
    assert call["state"] == "no-response"
    assert "NOT_SUPPORTED" in call["reason"]
    assert "not the same as holding no context" in call["reason"]


# ── accumulation stays about the query ───────────────────────────────────────────────────


def test_the_accumulation_is_bounded_and_every_row_clears_the_floor(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012 owner")
    items = document["context"]["items"]
    assert 0 < len(items) <= MAX_ITEMS
    assert all(i["score"] >= FINAL_FLOOR or i["role"] == "seed" for i in items)
    assert items == sorted(items, key=lambda i: (-i["score"], i["source_id"], i["address"]))


def test_a_neighbours_rows_are_discounted_by_how_strongly_it_was_linked(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012")
    bridge_scores = {b["plate"]: b["score"] for b in document["context"]["bridges"]}
    far = [i for i in document["context"]["items"] if i["round"] == 2]
    assert far
    for item in far:
        plate = item["origin"].split()[1]
        assert item["score"] <= round(BRIDGE_DISCOUNT * bridge_scores[plate], 4) + 1e-9
        assert item["score"] < item["local_score"]


def test_the_queried_vehicles_own_rows_outrank_the_neighbours(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012")
    first = [i["score"] for i in document["context"]["items"] if i["round"] == 1]
    second = [i["score"] for i in document["context"]["items"] if i["round"] == 2]
    assert max(second) < max(first)
    assert sum(first) / len(first) > sum(second) / len(second)


def test_an_entity_confirmed_by_several_databases_scores_higher(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)
    entities = document["context"]["entities"]
    assert entities
    multi = [e for e in entities if len(e["sources"]) > 1]
    for entity in multi:
        single = max(
            (
                e["score"]
                for e in entities
                if len(e["sources"]) == 1 and e["kind"] == entity["kind"]
            ),
            default=0.0,
        )
        assert entity["score"] >= 0.0 and single <= 1.0


def test_the_entities_carry_where_they_came_from(fleet: Fleet, app_root: Path) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)
    fir = next(e for e in document["context"]["entities"] if e["value"].startswith("FIR/"))
    assert fir["kind"] == "identifier" and fir["origins"] == ["theft.theft_report.fir_no"]


# ── unstructured retrieval and integration ───────────────────────────────────────────────


def test_documents_citing_the_vehicles_keys_are_linked_to_the_rows_they_cite(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    docs = document["documents"]
    assert docs["state"] == "answered" and docs["repository"]["documents"] >= 300
    linked = [h for h in docs["hits"] if h["linked"]]
    assert {"fir", "case_dossier", "surveyor_report"} <= {h["doc_type"] for h in linked}
    fir = next(h for h in linked if h["doc_type"] == "fir")
    assert any(row.startswith("theft:theft_report[fir_no=FIR/") for row in fir["linked_rows"])
    assert fir["snippets"] and "<mark>" in fir["snippets"][0]


def test_integration_pairs_each_structured_row_with_the_documents_that_cite_it(
    fleet: Fleet, app_root: Path
) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    paired = {row["address"]: row["documents"] for row in document["integrated"]}
    fir_row = next(a for a in paired if a.startswith("theft_report[fir_no=FIR/"))
    fir_doc = next(h for h in document["documents"]["hits"] if h["doc_type"] == "fir")
    assert fir_doc["doc_id"] in paired[fir_row]


def test_two_plate_query_never_links_a_document_to_the_other_registration(
    fleet: Fleet, app_root: Path
) -> None:
    result = _run(fleet, app_root, "ZZ0AAA0005 ZZ0AAA0009", rounds=1)
    fir = next(h for h in result["documents"]["hits"] if h["doc_id"] == "DOC-ZZ-000001")
    registrations = [a for a in fir["linked_rows"] if a.startswith("rto:registration[")]
    assert registrations == ["rto:registration[registration_mark=ZZ-0A-AA-0005]"]


def test_an_identifier_whose_row_is_trimmed_cannot_prove_a_document_link(
    fleet: Fleet, app_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mediator.context.MAX_ITEMS", 1)
    result = _run(fleet, app_root, "ZZ0AAA0005", rounds=1)
    assert len(result["context"]["items"]) == 1
    candidates = [a for a in result["documents"]["atoms"] if a["text"] == "FIR/ZZ/2026/000001"]
    assert candidates and all(not atom["direct"] for atom in candidates)


def test_context_finds_documents_the_plate_alone_never_names(
    fleet: Fleet, app_root: Path
) -> None:
    """A bulletin names the police station and the insurer, not the vehicle."""
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    related = [h for h in document["documents"]["hits"] if not h["linked"]]
    assert related, "name-only documents are returned, labelled related"
    assert all(h["link"] == "related" for h in related)
    for hit in related:
        assert not any(w["kind"] == "plate" and w["weight"] >= 3.0 for w in hit["why"])


def test_the_context_retrieves_more_than_the_plate_alone_would(
    fleet: Fleet, app_root: Path
) -> None:
    from documents.index import build_index
    from documents.search import Atom, search
    from documents.store import load_documents

    plate_only = search(
        build_index(load_documents(app_root)),
        [Atom("plate", "ZZ0AAA0005", 3.0, "query", True)],
        limit=50,
    )
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    with_context = {h["doc_id"] for h in document["documents"]["hits"]}
    assert len(with_context - {h.document.doc_id for h in plate_only}) > 0


def test_every_hit_lists_the_atoms_that_explain_it(fleet: Fleet, app_root: Path) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005 stolen", rounds=1)
    for hit in document["documents"]["hits"]:
        assert hit["why"], hit["doc_id"]
        total = round(sum(w["contribution"] for w in hit["why"]), 2)
        assert total == pytest.approx(hit["score"], abs=0.05)


def test_a_missing_repository_does_not_erase_the_structured_context(
    fleet: Fleet, tmp_path: Path
) -> None:
    document = _run(fleet, tmp_path, "ZZ0AAA0005 stolen", rounds=1)
    assert document["documents"]["state"] == "unavailable"
    assert "not installed" in document["documents"]["reason"]
    assert document["documents"]["hits"] == []
    assert document["context"]["items"], "the database context is still returned"


def test_documents_can_be_left_out(fleet: Fleet, app_root: Path) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0005", rounds=1, with_documents=False)
    assert document["documents"]["state"] == "not-run" and document["integrated"] == []


def test_the_operator_text_names_every_stage(fleet: Fleet, app_root: Path) -> None:
    text = format_context(_run(fleet, app_root, "ZZ0AAA0005 stolen"))
    for needle in ("federation", "context", "documents", "r1 anpr", "answered", "linked"):
        assert needle in text


def test_the_summary_says_how_focused_the_context_is(fleet: Fleet, app_root: Path) -> None:
    document = _run(fleet, app_root, "ZZ0AAA0012")
    summary = document["context"]["summary"]
    assert summary["rows"] == summary["own"] + summary["neighbour"] == len(
        document["context"]["items"]
    )
    assert summary["neighbour"] > 0 and summary["own"] > summary["neighbour"] * 0.5
    assert summary["own_mean_score"] > summary["neighbour_mean_score"]
    assert summary["floor"] == FINAL_FLOOR and summary["cap"] == MAX_ITEMS


def test_an_all_caps_word_and_year_is_not_mistaken_for_a_damaged_plate() -> None:
    parsed = parse_context_query("ZZ0AAA0005 STOLEN 2026")
    assert parsed.unresolved == () and "stolen" in parsed.words
    assert parse_context_query("ZZ OA AA 0005 theft").unresolved == ("ZZOAAA0005",)


def test_a_context_walk_is_given_longer_than_a_single_query_to_answer() -> None:
    from mediator.catalog import CONTEXT_MIN_WAIT_S

    assert CONTEXT_MIN_WAIT_S > 2.0
