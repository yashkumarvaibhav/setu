"""Part C step 3, the unstructured side: a repository and a context-driven retriever.

What is under test is the retriever's *judgement*: that a plate is found in any spelling, that a
name is a phrase, that a document citing a key is linked and one sharing a name is merely
related, and that every score can be explained by the atoms that matched.
"""

from __future__ import annotations

from os import utime
from pathlib import Path

import pytest

from documents.index import (
    alnum,
    analyze,
    build_index,
    id_marker,
    is_plate,
    plate_marker,
    words_of,
)
from documents.model import Document
from documents.search import Atom, search
from documents.store import (
    RepositoryUnavailable,
    install_from_corpus,
    load_documents,
    signature,
    store_path,
)
from mediator.context import document_index
from sources.generator.build import Corpus


def _doc(number: int, body: str, title: str = "A note", kind: str = "note") -> Document:
    return Document(
        doc_id=f"DOC-T-{number:03d}",
        doc_type=kind,
        title=title,
        issued_by="Test Authority",
        published_on="2026-08-01",  # type: ignore[arg-type]
        body=body,
    )


# ── recognising what free text says ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    ["ZZ 0A AA 0005", "ZZ-0A-AA-0005", "zz0aaa0005", "ZZ0AAA0005", "Zz 0a aA 0005"],
)
def test_one_plate_is_one_marker_whatever_its_spelling(text: str) -> None:
    assert is_plate(text)
    assert plate_marker(text) == "plate:zz0aaa0005"


@pytest.mark.parametrize("text", ["MH 12 A 1234", "UP16ABC1234", "22 BH 1234 AB", "DL 8C AB 1234"])
def test_state_and_bharat_series_plates_are_recognised(text: str) -> None:
    assert is_plate(text)


@pytest.mark.parametrize("text", ["NH-ZZ-9", "IMV-196", "2026 04", "FIR/ZZ/2026/000001", "hello"])
def test_things_that_are_not_plates_are_not_plates(text: str) -> None:
    assert not is_plate(text)


def test_identifiers_become_markers_and_are_not_split_into_words() -> None:
    tokens, _spans, markers = analyze(
        "FIR/ZZ/2026/000001 and CHL-ZZ-2026-000002 under policy QORIN20260000556"
    )
    assert id_marker("FIR/ZZ/2026/000001") in markers
    assert id_marker("CHL-ZZ-2026-000002") in markers
    assert id_marker("QORIN20260000556") in markers
    assert "000001" not in tokens


def test_a_damaged_plate_is_a_different_marker_nothing_is_repaired() -> None:
    assert plate_marker("ZZ 0A AA 0005") != plate_marker("ZZ OA AA 0005")


def test_names_are_matched_as_phrases_not_as_loose_words() -> None:
    index = build_index(
        [
            _doc(1, "Qorin Assurance settled the claim."),
            _doc(2, "Assurance was given; the Qorin river flooded."),
        ]
    )
    hits = search(index, [Atom("phrase", "Qorin Assurance", 1.0)], limit=5)
    assert [h.document.doc_id for h in hits] == ["DOC-T-001"]


# ── ranking and linking ──────────────────────────────────────────────────────────────────


def test_a_document_citing_a_key_is_linked_and_one_sharing_a_name_is_related() -> None:
    index = build_index(
        [
            _doc(1, "Vehicle zz-0a-aa-0005 was reported. Owner Qanzuk Syvdor of Fixturebad."),
            _doc(2, "Qanzuk Syvdor wrote about another matter entirely."),
            _doc(3, "Unrelated bulletin about speed limits."),
        ]
    )
    hits = search(
        index,
        [
            Atom("plate", "ZZ0AAA0005", 3.0, "query", direct=True),
            Atom("phrase", "Qanzuk Syvdor", 1.2, "rto.owner.owner_full_name"),
        ],
        limit=5,
    )
    by_id = {h.document.doc_id: h for h in hits}
    assert set(by_id) == {"DOC-T-001", "DOC-T-002"}
    assert by_id["DOC-T-001"].linked and not by_id["DOC-T-002"].linked
    assert hits[0].document.doc_id == "DOC-T-001"
    assert by_id["DOC-T-001"].score > by_id["DOC-T-002"].score


def test_a_key_cited_by_most_of_the_repository_is_vocabulary_not_a_link() -> None:
    docs = [
        _doc(i, f"Challan number {i} under section IMV-196 of the framework.") for i in range(40)
    ]
    index = build_index(docs)
    atom = Atom("identifier", "IMV-196", 2.0, "morth.challan.section", True)
    hits = search(index, [atom], limit=3)
    assert hits and not any(h.linked for h in hits)


def test_a_rarer_match_outweighs_a_commoner_one() -> None:
    docs = [_doc(i, "Fixturebad police station report.") for i in range(20)]
    docs.append(_doc(99, "Fixturebad police station report. Vehicle ZZ0AAA0005 recovered."))
    index = build_index(docs)
    top = search(
        index,
        [Atom("phrase", "Fixturebad", 1.0), Atom("plate", "ZZ0AAA0005", 1.0, direct=True)],
        limit=1,
    )[0]
    assert top.document.doc_id == "DOC-T-099"


def test_coverage_is_the_share_of_the_context_a_document_bears_on() -> None:
    index = build_index([_doc(1, "alpha beta gamma"), _doc(2, "alpha only")])
    hits = search(
        index,
        [Atom("word", "alpha", 1.0), Atom("word", "beta", 1.0), Atom("word", "gamma", 2.0)],
        limit=5,
    )
    by_id = {h.document.doc_id: h for h in hits}
    assert by_id["DOC-T-001"].coverage == 1.0
    assert by_id["DOC-T-002"].coverage == pytest.approx(0.25)


def test_a_minimum_coverage_drops_documents_that_barely_touch_the_context() -> None:
    index = build_index([_doc(1, "alpha beta gamma"), _doc(2, "alpha only")])
    atoms = [Atom("word", "alpha", 1.0), Atom("word", "beta", 1.0), Atom("word", "gamma", 2.0)]
    kept = search(index, atoms, limit=5, min_coverage=0.5)
    assert [h.document.doc_id for h in kept] == ["DOC-T-001"]


def test_every_score_is_explained_by_the_atoms_that_matched() -> None:
    index = build_index([_doc(1, "Qorin Assurance policy QORIN20260000556 for ZZ0AAA0005.")])
    hit = search(
        index,
        [
            Atom("plate", "ZZ0AAA0005", 3.0, "query", True),
            Atom("identifier", "QORIN20260000556", 2.0, "insurance.policy.policy_no", True),
            Atom("phrase", "Qorin Assurance", 1.0, "insurance.insurer.insurer_name"),
            Atom("phrase", "Somebody Else", 1.0, "rto.owner.owner_full_name"),
        ],
    )[0]
    assert {m.atom.text for m in hit.matches} == {
        "ZZ0AAA0005", "QORIN20260000556", "Qorin Assurance",
    }
    assert hit.score == pytest.approx(sum(m.contribution for m in hit.matches), abs=1e-3)


def test_an_empty_context_or_repository_finds_nothing() -> None:
    assert search(build_index([]), [Atom("word", "x", 1.0)]) == []
    assert search(build_index([_doc(1, "x y")]), []) == []


def test_snippets_mark_the_match_and_escape_the_document() -> None:
    index = build_index([_doc(1, "Notice: <script>alert(1)</script> vehicle ZZ0AAA0005 was seen.")])
    hit = search(index, [Atom("plate", "ZZ0AAA0005", 3.0, direct=True)])[0]
    html = hit.snippets[0].html
    assert "<mark>ZZ0AAA0005</mark>" in html
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_stemming_is_deliberately_tiny() -> None:
    assert words_of("The vehicles were stolen") == ["vehicle", "stolen"]
    assert words_of("claims recovered") == ["claim", "recover"]
    assert words_of("class") == ["class"], "a double s is not a plural"
    assert alnum("FIR/ZZ/2026/000001") == "firzz2026000001"


# ── the repository ───────────────────────────────────────────────────────────────────────


def test_the_corpus_has_documents_of_many_kinds(corpus: Corpus) -> None:
    kinds = {d["doc_type"] for d in corpus.documents}
    assert {
        "fir", "recovery_memo", "scrappage_certificate", "surveyor_report", "case_dossier",
        "challan_notice", "violation_notice", "transfer_letter", "lien_letter", "grievance",
        "bulletin",
    } <= kinds
    assert len(corpus.documents) >= 300


def test_documents_carry_no_machine_readable_link_to_a_row(corpus: Corpus) -> None:
    allowed = {"doc_id", "doc_type", "title", "issued_by", "published_on", "body"}
    assert all(set(d) == allowed for d in corpus.documents)


def test_the_same_plate_is_written_in_several_spellings(corpus: Corpus) -> None:
    seen: set[str] = set()
    for doc in corpus.documents:
        for token in ("ZZ0AAA", "zz0aaa", "ZZ-0A-AA-", "ZZ 0A AA "):
            if token in doc["body"]:
                seen.add(token)
    assert len(seen) == 4


def test_install_validates_and_is_idempotent(tmp_path: Path, corpus: Corpus) -> None:
    from sources.generator import emit_corpus

    emit_corpus(tmp_path / "var" / "corpus")
    first = install_from_corpus(tmp_path)
    again = install_from_corpus(tmp_path)
    assert first == again and first.documents == len(corpus.documents)
    assert len(load_documents(tmp_path)) == first.documents
    assert len(signature(tmp_path)) == first.documents


def test_removing_an_indexed_empty_repository_reports_unavailability(tmp_path: Path) -> None:
    target = store_path(tmp_path)
    target.mkdir(parents=True)
    assert document_index(tmp_path).size == 0
    target.rmdir()
    with pytest.raises(RepositoryUnavailable, match="not installed"):
        document_index(tmp_path)


def test_an_edit_to_an_older_document_rebuilds_the_index(tmp_path: Path) -> None:
    target = store_path(tmp_path)
    target.mkdir(parents=True)
    older, newer = target / "a.json", target / "b.json"
    older.write_text(_doc(1, "before").model_dump_json(), encoding="utf-8")
    newer.write_text(_doc(2, "unchanged").model_dump_json(), encoding="utf-8")
    utime(older, (100, 100))
    assert document_index(tmp_path).documents[0].doc.body == "before"
    older.write_text(_doc(1, "revised contents").model_dump_json(), encoding="utf-8")
    utime(older, (101, 101))
    assert document_index(tmp_path).documents[0].doc.body == "revised contents"


def test_related_results_require_the_topic_and_a_compatible_plate() -> None:
    index = build_index([
        _doc(1, "Qorin Assurance and Cohort Road PS investigate vehicle theft."),
        _doc(2, "Qorin Assurance and Cohort Road PS announce a speed limit."),
        _doc(3, "Qorin Assurance and Cohort Road PS investigate theft of ZZ0AAA0009."),
        _doc(4, "ZZ0AAA0005 was seen near the office."),
    ])
    hits = search(
        index,
        [Atom("plate", "ZZ0AAA0005", 3.0, direct=True),
         Atom("phrase", "Qorin Assurance", 1.0, entity="organisation"),
         Atom("phrase", "Cohort Road PS", 1.0, entity="organisation")],
        min_entities=2,
        anchor_entities=frozenset({"organisation"}),
        topic_terms=frozenset({"stolen", "theft"}),
    )
    assert {hit.document.doc_id: hit.linked for hit in hits} == {
        "DOC-T-001": False,
        "DOC-T-004": True,
    }


def test_a_plate_still_links_when_many_documents_cite_it() -> None:
    index = build_index([_doc(i, "Notice for plate ZZ0AAA0005") for i in range(14)])
    hits = search(index, [Atom("plate", "ZZ0AAA0005", 3.0, direct=True)], limit=14)
    assert len(hits) == 14 and all(hit.linked for hit in hits)


def test_an_uninstalled_repository_is_unavailable_not_empty(tmp_path: Path) -> None:
    with pytest.raises(RepositoryUnavailable, match="not installed"):
        load_documents(tmp_path)
    with pytest.raises(RepositoryUnavailable, match="no document corpus"):
        install_from_corpus(tmp_path)


def test_a_malformed_document_refuses_the_install(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "bad.json").write_text('{"doc_id": "nope"}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.json"):
        install_from_corpus(tmp_path, corpus_dir)
    assert not store_path(tmp_path).exists()


def test_the_real_repository_finds_a_fixtures_documents(app_root: Path) -> None:
    index = build_index(load_documents(app_root))
    hits = search(
        index,
        [Atom("plate", "ZZ0AAA0005", 3.0, "query", True)],
        limit=20,
    )
    types = {h.document.doc_type for h in hits}
    assert {"fir", "case_dossier", "surveyor_report"} <= types
    assert all(h.linked for h in hits)


def test_two_shared_places_are_geography_not_correlation() -> None:
    index = build_index(
        [
            _doc(1, "A notice near Fixture km 7 in Fixturebad."),
            _doc(2, "A notice near Fixture km 7 in Fixturebad by Cohort Road PS."),
        ]
    )
    atoms = [
        Atom("phrase", "Fixture km 7", 1.0, "anpr.cameras.location_name", False, "place"),
        Atom("phrase", "Fixturebad", 1.0, "rto.owner.city", False, "place"),
        Atom("phrase", "Cohort Road PS", 1.0, "theft.theft_report.police_station", False,
             "organisation"),
    ]
    plain = search(index, atoms, min_entities=2)
    assert {h.document.doc_id for h in plain} == {"DOC-T-001", "DOC-T-002"}
    anchored = search(
        index, atoms, min_entities=2, anchor_entities=frozenset({"person", "organisation"})
    )
    assert [h.document.doc_id for h in anchored] == ["DOC-T-002"]


def test_a_vocabulary_key_does_not_link_the_rows_it_came_from() -> None:
    docs = [_doc(i, f"Challan {i} under section IMV-196.") for i in range(40)]
    index = build_index(docs)
    hit = search(
        index, [Atom("identifier", "IMV-196", 2.0, "morth.challan.section", True)], limit=1
    )[0]
    assert not any(m.specific for m in hit.matches) and not hit.linked


def test_hyphenated_words_stay_words_and_only_codes_become_identifiers() -> None:
    tokens, _spans, markers = analyze("Uninsured-vehicle drive by Sub-Inspector near NH-ZZ-9")
    assert {*words_of("uninsured"), "vehicle", "sub", "inspector"} <= set(tokens)
    assert set(markers) == {id_marker("NH-ZZ-9")}
    index = build_index([_doc(1, "x", title="Uninsured-vehicle drive")])
    assert search(index, [Atom("word", "uninsured", 1.0)])
