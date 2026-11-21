"""The context & documents screen (Part C): what the operator sees of the pipeline.

The page renders the mediator's context document unchanged: which databases answered (and
which did not), the rows each reached through its own foreign keys, the neighbouring vehicles
followed, and the documents integrated with the rows they cite. A silent database must look
silent — never like a database with nothing to say (`§14.2`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from gui.app import MediatorUnreachable, create_app

SOURCES = ("anpr", "insurance", "rto", "theft", "morth")


def _call(source_id: str, state: str = "answered", round_number: int = 1) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "round": round_number,
        "subject": "ZZ0AAA0005",
        "state": state,
        "latency_ms": 12,
        "seeds": 1 if state == "answered" else 0,
        "reached": 3 if state == "answered" else 0,
        "relations": ["registration", "owner"] if state == "answered" else [],
        "reason": "TRANSPORT: connection refused" if state == "no-response" else "",
        "notes": [],
    }


def _item(source_id: str, relation: str, label: str, **over: Any) -> dict[str, Any]:
    base = {
        "source_id": source_id,
        "address": f"{relation}[k=1]",
        "relation": relation,
        "label": label,
        "key": {"k": 1},
        "row": {},
        "hop": 0,
        "role": "seed",
        "via": [],
        "local_score": 1.0,
        "score": 1.0,
        "matched_terms": [],
        "round": 1,
        "origin": "query",
    }
    base.update(over)
    return base


def _document(
    *, silent: str | None = None, documents: dict[str, Any] | None = None
) -> dict[str, Any]:
    calls = [_call(s, "no-response" if s == silent else "answered") for s in SOURCES]
    items = [
        _item("rto", "registration", "registration: ZZ-0A-AA-0005 · Vahan · Estate"),
        _item("rto", "owner", "owner: 8 · Qanzuk Syvdor", hop=1, role="parent",
              via=["registration.owner_id → owner.owner_id"], score=0.85),
        _item("theft", "theft_report", "theft_report: FIR/ZZ/2026/000001 · Cohort Road PS"),
        _item("insurance", "policy", "policy: QORIN20260000556", round=2, score=0.28,
              origin="bridge ZZ0AAA0454 (via rto.registration.registration_mark)"),
    ]
    return {
        "query": {
            "raw": "ZZ0AAA0005 stolen",
            "plates": ["ZZ0AAA0005"],
            "words": ["stolen"],
            "expansions": ["theft", "fir"],
            "unresolved": [],
        },
        "federation": {
            "calls": calls,
            "bridges_followed": ["ZZ0AAA0454"],
            "rounds": 2,
            "completeness": 0.8 if silent else 1.0,
            "silent": [silent] if silent else [],
        },
        "context": {
            "items": [i for i in items if i["source_id"] != silent],
            "edges": [],
            "entities": [
                {"kind": "person", "value": "Qanzuk Syvdor", "score": 0.85,
                 "sources": ["rto", "morth"], "origins": ["rto.owner.owner_full_name"],
                 "count": 2, "round": 1},
            ],
            "bridges": [
                {"plate": "ZZ0AAA0454", "score": 0.47, "via": [],
                 "found_in": "rto.registration.registration_mark",
                 "reason": "", "sources": ["rto"]},
            ],
            "by_source": {},
            "summary": {"rows": 4, "own": 3, "neighbour": 1, "mean_score": 0.8,
                        "own_mean_score": 0.95, "neighbour_mean_score": 0.28,
                        "floor": 0.2, "cap": 120},
        },
        "documents": documents
        or {
            "state": "answered",
            "repository": {"documents": 339},
            "atoms": [],
            "hits": [
                {
                    "doc_id": "DOC-ZZ-000001", "doc_type": "fir",
                    "title": "FIR FIR/ZZ/2026/000001 — vehicle theft",
                    "issued_by": "Cohort Road PS", "published_on": "2026-07-16",
                    "score": 44.7, "coverage": 1.0, "linked": True, "link": "linked",
                    "why": [{"kind": "plate", "text": "ZZ0AAA0005", "origin": "query",
                             "weight": 3.0, "count": 1, "document_frequency": 6,
                             "contribution": 20.0}],
                    "snippets": ["registration <mark>ZZ0AAA0005</mark> was stolen"],
                    "linked_rows": ["theft:theft_report[fir_no=FIR/ZZ/2026/000001]"],
                },
                {
                    "doc_id": "DOC-ZZ-000304", "doc_type": "bulletin",
                    "title": "Uninsured-vehicle drive", "issued_by": "State Traffic Police",
                    "published_on": "2026-08-01", "score": 7.9, "coverage": 0.26,
                    "linked": False, "link": "related",
                    "why": [{"kind": "phrase", "text": "Cohort Road PS",
                             "origin": "theft.theft_report.police_station",
                             "weight": 1.0, "count": 1, "document_frequency": 18,
                             "contribution": 3.0}],
                    "snippets": ["<mark>Cohort Road PS</mark> will run a drive"],
                    "linked_rows": [],
                },
            ],
        },
        "integrated": [
            {"source_id": "theft", "address": "theft_report[fir_no=FIR/ZZ/2026/000001]",
             "label": "theft_report: FIR/ZZ/2026/000001", "score": 1.0,
             "documents": ["DOC-ZZ-000001"]},
        ],
        "wall_ms": 120,
    }


def _client(context: Callable[[str], dict[str, Any]]) -> TestClient:
    return TestClient(
        create_app(lookup=lambda _c: {"kind": "not_found"}, context=context, require_login=False)
    )


def test_the_idle_page_offers_examples_and_asks_nothing() -> None:
    called: list[str] = []
    response = _client(lambda q: called.append(q) or _document()).get("/context")
    assert response.status_code == 200 and not called
    assert "ZZ0AAA0005 stolen vehicle" in response.text
    assert "Ask about a vehicle, a person or a topic" in response.text


def test_top_candidates_precede_details_and_preserve_topic_in_links() -> None:
    doc = _document()
    doc["candidates"] = {
        "fallback": True, "repository_available": True, "state": "answered",
        "items": [{"plate": "ZZ0AAA0006", "score": 4.0, "exact": False,
                   "sources": [], "documents": ["DOC-ZZ-000001"],
                   "reasons": ["Cited in documents matching the query topic or name"]}],
    }
    response = _client(lambda _q: doc).get("/context", params={"q": "ZZ9ZZZ9999 stolen"})
    assert response.status_code == 200
    html = response.text
    assert html.index("Top 3 vehicle candidates") < html.index("1. How the query was read")
    assert "/context?q=ZZ0AAA0006%20stolen" in html
    assert "alternative suggestions" in html
    assert "Document evidence only" in html


def test_empty_candidates_show_search_finished() -> None:
    doc = _document()
    doc["candidates"] = {
        "fallback": True, "repository_available": True, "state": "empty", "items": [],
    }
    html = _client(lambda _q: doc).get("/context", params={"q": "unknown"}).text
    assert "No relevant vehicle candidates found" in html
    assert "Search finished." in html


def test_the_result_names_every_stage_of_the_pipeline() -> None:
    response = _client(lambda _q: _document()).get("/context", params={"q": "ZZ0AAA0005 stolen"})
    html = response.text
    assert response.status_code == 200
    for heading in (
        "How the query was read", "Databases asked", "Context accumulated",
        "Documents integrated", "Structured rows and the documents that cite them",
    ):
        assert heading in html
    assert "theft, fir" in html, "thesaurus words are shown apart from the user's own"


def test_each_database_is_shown_with_its_tables_and_the_path_that_reached_them() -> None:
    html = _client(lambda _q: _document()).get("/context", params={"q": "x"}).text
    assert "rto.registration" in html and "rto.owner" in html
    assert "registration.owner_id → owner.owner_id" in html
    assert "round 2" in html and "bridge ZZ0AAA0454" not in html  # origin is data, not chrome


def test_neighbouring_vehicles_followed_across_databases_are_flagged() -> None:
    html = _client(lambda _q: _document()).get("/context", params={"q": "x"}).text
    assert "ZZ0AAA0454" in html and "followed in round 2" in html


def test_linked_and_related_documents_are_separate_and_explained() -> None:
    html = _client(lambda _q: _document()).get("/context", params={"q": "x"}).text
    assert "Linked to the databases" in html and "Related by name or place" in html
    assert "<mark>ZZ0AAA0005</mark>" in html
    assert "Why this document" in html and "document_frequency" not in html
    assert "theft:theft_report[fir_no=FIR/ZZ/2026/000001]" in html


def test_a_silent_database_looks_silent_not_empty() -> None:
    html = _client(lambda _q: _document(silent="insurance")).get(
        "/context", params={"q": "x"}
    ).text
    assert "Degraded context" in html
    assert "insurance did not respond" in html
    assert "Completeness across rounds" in html
    assert "no response" in html.lower()


def test_incomplete_lookup_and_unresolved_plate_are_visible() -> None:
    document = _document()
    document["federation"]["incomplete"] = ["anpr"]
    document["query"]["unresolved"] = ["ZZOAAA0005"]
    html = _client(lambda _q: document).get("/context", params={"q": "x"}).text
    assert "anpr returned incomplete results" in html
    assert "Unresolved plates" in html and "ZZOAAA0005" in html


def test_an_unavailable_document_repository_does_not_hide_the_database_context() -> None:
    docs = {"state": "unavailable", "reason": "the document repository is not installed",
            "hits": [], "atoms": []}
    html = _client(lambda _q: _document(documents=docs)).get("/context", params={"q": "x"}).text
    assert "The document repository" in html and "not installed" in html
    assert "registration: ZZ-0A-AA-0005" in html


def test_an_empty_repository_answer_is_not_an_outage() -> None:
    docs = {"state": "empty", "repository": {"documents": 339}, "atoms": [], "hits": []}
    html = _client(lambda _q: _document(documents=docs)).get("/context", params={"q": "x"}).text
    assert "No document bears on this context" in html
    assert "unavailable" not in html.lower() or "document repository" not in html


def test_a_bad_query_is_a_400_with_the_reason() -> None:
    def refuse(_q: str) -> dict[str, Any]:
        raise ValueError("the query names no exact plate and no content word")

    response = _client(refuse).get("/context", params={"q": "the"})
    assert response.status_code == 400
    assert "names no exact plate" in response.text


def test_an_unreachable_mediator_is_a_502_never_an_empty_context() -> None:
    def down(_q: str) -> dict[str, Any]:
        raise MediatorUnreachable("Setu could not reach the registry service.")

    response = _client(down).get("/context", params={"q": "ZZ0AAA0005"})
    assert response.status_code == 502
    assert "could not reach" in response.text and "Degraded context" not in response.text


def test_the_page_is_in_the_navigation() -> None:
    html = _client(lambda _q: _document()).get("/context").text
    assert 'href="/context"' in html and "Context &amp; documents" in html


def test_no_internal_object_leaks_into_the_federation_report() -> None:
    html = _client(lambda _q: _document()).get("/context", params={"q": "x"}).text
    assert "built-in method" not in html and "&lt;" not in html.split("Databases asked")[1][:2000]
    assert "3 rows reached across registration, owner" in html


def test_the_page_states_how_focused_the_accumulation_is() -> None:
    html = _client(lambda _q: _document()).get("/context", params={"q": "x"}).text
    assert "4 rows kept (floor 0.20, cap 120)" in html
    assert "1 from neighbouring vehicles" in html
