from datetime import date

from documents.index import build_index
from documents.model import Document
from mediator.context_candidates import rank_candidates
from mediator.intent import parse_context_query


def _doc(number: int, body: str) -> Document:
    return Document(
        doc_id=f"DOC-TEST-{number}", doc_type="report", title="Vehicle report",
        issued_by="Test station", published_on=date(2026, 1, 1), body=body,
    )


def test_unknown_plate_returns_three_unique_topic_candidates() -> None:
    index = build_index([
        _doc(n, f"Stolen vehicle ZZ0AAA{n:04d} reported to police.") for n in range(1, 6)
    ] + [_doc(6, "Stolen vehicle ZZ 0A AA 0001. Repeated report."),
         _doc(7, "ZZ0AAA0007 passed its fitness inspection.")])
    result = rank_candidates(parse_context_query("ZZ9ZZZ9999 stolen"), [], {}, index)
    plates = [c["plate"] for c in result["items"]]
    assert result["fallback"]
    assert len(plates) == len(set(plates)) == 3
    assert "ZZ9ZZZ9999" not in plates
    assert "ZZ0AAA0007" not in plates
    assert all(c["documents"] and not c["sources"] for c in result["items"])


def test_exact_citation_is_ranked_first_and_fewer_than_three_is_valid() -> None:
    index = build_index([
        _doc(1, "Stolen ZZ0AAA0005."),
        _doc(2, "Stolen theft investigation FIR stolen ZZ0AAA0006."),
    ])
    result = rank_candidates(parse_context_query("ZZ0AAA0005 stolen"), [], {}, index)
    assert len(result["items"]) == 2
    assert result["items"][0]["plate"] == "ZZ0AAA0005"
    # A document citation alone must not assert that the database has this plate.
    assert result["fallback"]


def test_plate_only_suggestions_are_close_not_arbitrary() -> None:
    index = build_index([_doc(1, "Vehicle ZZ0AAA0005."), _doc(2, "Vehicle DL8CAB1234.")])
    result = rank_candidates(parse_context_query("ZZ0AAA0006"), [], {}, index)
    assert [c["plate"] for c in result["items"]] == ["ZZ0AAA0005"]


def test_no_evidence_finishes_empty() -> None:
    index = build_index([_doc(1, "Vehicle ZZ0AAA0005.")])
    for repository in (index, None):
        result = rank_candidates(parse_context_query("nonexistenttopic"), [], {}, repository)
        assert result["state"] == "empty"
        assert result["items"] == []


def test_topic_only_returns_vehicle_numbers() -> None:
    index = build_index([_doc(1, "Stolen vehicle ZZ0AAA0005 on 22 July 2026.")])
    result = rank_candidates(parse_context_query("stolen"), [], {}, index)
    assert [c["plate"] for c in result["items"]] == ["ZZ0AAA0005"]
    assert not result["fallback"]
