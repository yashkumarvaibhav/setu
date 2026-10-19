"""SETU-0067 entire threshold sets, context, independent origins and scorer changes."""

from pathlib import Path

from common.records import QueryContext, QueryInput, make_snapshot
from record_match.five import rank_all
from record_match.rank import load_config

ROOT = Path(__file__).resolve().parents[2]
TARGET = "ZZ0ABA0060"
NOISY = "ZZOABA006O"
# The SETU-0060..0067 provisional scorer, still selectable by config.
WEIGHTED = {
    "plate_measures": "weighted_levenshtein",
    "plate_weights": "1",
    "eligibility": "distance",
    "max_distance": 2.0,
}


def snapshots():
    return (
        make_snapshot(
            "rto",
            [
                (
                    "registration",
                    {"registration_mark": TARGET},
                    {"registration_mark": TARGET, "model": "Swift", "colour": "BLUE"},
                ),
                (
                    "registration",
                    {"registration_mark": "ZZ0ABA0061"},
                    {"registration_mark": "ZZ0ABA0061", "model": "Truck", "colour": "RED"},
                ),
            ],
        ),
        make_snapshot(
            "anpr",
            [
                ("plate_reads", {"read_id": 900060}, {"plate_text": NOISY, "camera_id": "CAM"}),
                (
                    "observed_vehicle",
                    {"read_id": 900060},
                    {"model_seen": "Swfit", "colour_seen": "BLU"},
                ),
                ("plate_reads", {"read_id": 900061}, {"plate_text": "ORPHAN9999"}),
            ],
        ),
        make_snapshot(
            "insurance",
            [
                ("policy", {"policy_no": "POL"}, {"vehicle_regn": NOISY}),
                ("claim", {"claim_id": "CLAIM"}, {"policy_no": "POL"}),
            ],
        ),
        make_snapshot(
            "theft",
            [
                ("theft_report", {"fir_no": "FIR"}, {"veh_reg_num": NOISY}),
                ("scrappage", {"cert_no": "CERT"}, {"veh_reg_num": NOISY}),
            ],
        ),
        make_snapshot(
            "morth",
            [
                ("challan", {"challan_no": "CH"}, {"vehicle_id": NOISY}),
                ("enforcement_case", {"case_ref": "CASE"}, {"vehicle_id": NOISY}),
            ],
        ),
    )


def ids(result, candidate):
    group = result.record_sets[candidate.record_set]
    return {i for g in group.groups for i in g.record_ids}


def test_forward_union_and_reverse_all_native_relations_no_transitive_merge():
    snaps = snapshots()
    cfg = load_config(ROOT)
    result = rank_all((QueryInput(text=TARGET),), snaps, cfg)
    target = next(c for c in result.candidates if c.plate.raw == TARGET)
    assert {result.records[i].plate.record.source_id for i in ids(result, target)} == {
        "anpr",
        "rto",
        "insurance",
        "theft",
        "morth",
    }
    assert {
        "policy",
        "claim",
        "challan",
        "enforcement_case",
        "theft_report",
        "scrappage",
        "plate_reads",
    } <= {result.records[i].plate.record.relation for i in ids(result, target)}
    # Approximate associations remain separate unresolved native candidates.
    assert any(c.identity_kind == "unresolved" and c.plate.raw == NOISY for c in result.candidates)
    rev = rank_all((QueryInput(text=TARGET),), snaps, cfg, reverse=True)
    assert {
        (c.plate.record.source_id, c.plate.record.relation, str(c.plate.record.key))
        for c in rev.candidates
    } == {
        (
            result.records[i].plate.record.source_id,
            result.records[i].plate.record.relation,
            str(result.records[i].plate.record.key),
        )
        for i in ids(result, target)
    }
    orphan = rank_all((QueryInput(text="ORPHAN9999"),), snaps, cfg)
    assert orphan.candidates[0].identity_kind == "unresolved"
    no_rto = rank_all((QueryInput(text=TARGET),), snaps[1:], cfg)
    assert {c.plate.record.source_id for c in no_rto.candidates} >= {
        "anpr",
        "insurance",
        "theft",
        "morth",
    }
    assert all(c.identity_kind == "unresolved" for c in no_rto.candidates)


def test_context_is_fuzzy_reranking_not_filter_and_stored_anpr_is_independent():
    snaps, cfg = snapshots(), load_config(ROOT)
    ctx = QueryContext(model="Swfit", colour="BLU")
    result = rank_all((QueryInput(text=TARGET),), snaps, cfg, context=ctx)
    target = next(c for c in result.candidates if c.plate.raw == TARGET)
    components = {c.field: c for c in target.context_evidence}
    assert 0 < components["model"].score < 1 and components["model"].state == "agreement"
    assert 0 < components["colour"].score < 1 and components["colour"].state == "agreement"
    conflict = rank_all(
        (QueryInput(text=TARGET),), snaps, cfg, context=QueryContext(model="Truck", colour="RED")
    )
    assert {c.plate.raw for c in conflict.candidates} == {c.plate.raw for c in result.candidates}

    def vehicles(r):
        return [c.plate.raw for c in r.candidates if c.identity_kind == "vehicle"]

    assert vehicles(result)[0] == TARGET and vehicles(conflict)[0] == "ZZ0ABA0061"
    stored = rank_all((QueryInput(text=TARGET),), snaps, cfg, context=QueryContext(read_id=900060))
    target = next(c for c in stored.candidates if c.plate.raw == TARGET)
    assert next(c for c in target.context_evidence if c.field == "model").left.record.key == {
        "read_id": 900060
    }
    own = next(c for c in stored.candidates if c.plate.record.source_id == "anpr")
    assert all(c.state != "agreement" for c in own.context_evidence)
    assert next(c for c in target.context_evidence if c.field == "jurisdiction").score is None


def test_duplicate_hypotheses_search_distinct_union_and_stable_full_oracle():
    snaps, cfg = snapshots(), load_config(ROOT)
    queries = (
        *(QueryInput(text=NOISY, origin="ocr") for _ in range(5)),
        QueryInput(text=TARGET, origin="ocr"),
    )
    result = rank_all(queries, snaps, cfg)
    assert [(g.text, g.count, g.total) for g in result.input_groups] == [
        (NOISY, 5, 6),
        (TARGET, 1, 6),
    ]
    assert all(len(c.query_matches) <= 2 for c in result.candidates)
    full = rank_all(queries, snaps, cfg, exhaustive=True)

    def semantic(r):
        return [(c.plate.raw, c.distance, c.rank_score) for c in r.candidates]

    assert semantic(result) == semantic(full)
    changed = dict(
        cfg,
        plate_measures="jaro_winkler",
        plate_weights="1",
        eligibility="similarity",
        min_similarity=0.8,
    )
    alternate = rank_all(queries, snaps, changed)
    assert alternate.candidates and any(t.fallback_queries for t in alternate.retrieval)
    assert "jaro_winkler" in alternate.candidates[0].plate_scores


def test_one_current_response_per_source_rto_down_and_cap_remain_distinct():
    from collections import Counter

    import httpx

    from common.vocabulary import WireFormat
    from mediator.catalog import SourceCatalog, SourceRegistration
    from mediator.record_search import match_vehicles

    snapshots_by_source = {s.source_id: s for s in snapshots()}
    calls = Counter()

    def serve(request):
        source = request.url.host
        calls[source] += 1
        assert request.url.path == "/records"
        if source == "rto":
            raise httpx.ConnectError("offline")
        snap = snapshots_by_source[source]
        if source == "morth":
            snap = snap.model_copy(update={"complete": False, "reason": "row_cap", "cap": 2})
        return httpx.Response(200, json=snap.model_dump(mode="json"))

    catalog = SourceCatalog(
        tuple(SourceRegistration(s, "http://" + s, WireFormat.JSON) for s in snapshots_by_source),
        client=httpx.Client(transport=httpx.MockTransport(serve)),
    )
    result = match_vehicles(ROOT, TARGET, catalog=catalog)
    assert calls == dict.fromkeys(snapshots_by_source, 1)
    assert result.kind == "incomplete" and not result.complete
    assert result.message == "Results incomplete: source row cap exceeded"
    assert {s.source_id: s.state for s in result.sources} == {
        "rto": "no-response",
        "anpr": "answered",
        "insurance": "answered",
        "theft": "answered",
        "morth": "incomplete",
    }
    assert {c.plate.record.source_id for c in result.candidates} >= {
        "anpr",
        "insurance",
        "theft",
        "morth",
    }
    assert all(c.identity_kind == "unresolved" for c in result.candidates)


def test_each_measure_and_combination_retrieves_entire_exhaustive_set():
    import pytest

    cfg = load_config(ROOT)
    for name in (
        "levenshtein",
        "weighted_levenshtein",
        "jaro",
        "jaro_winkler",
        "jaccard",
        "dice",
        "ratcliff_obershelp",
        "tfidf_cosine",
        "jaro_winkler,dice",
    ):
        names = name.split(",")
        settings = dict(
            cfg,
            plate_measures=name,
            plate_weights=",".join(str(1 / len(names)) for _ in names),
            eligibility="similarity",
            min_similarity=0.6,
        )
        indexed = rank_all((QueryInput(text=NOISY),), snapshots(), settings, reverse=True)
        full = rank_all(
            (QueryInput(text=NOISY),), snapshots(), settings, reverse=True, exhaustive=True
        )
        assert [(c.plate.raw, c.rank_score) for c in indexed.candidates] == [
            (c.plate.raw, c.rank_score) for c in full.candidates
        ]
    with pytest.raises(ValueError):
        rank_all((QueryInput(text=TARGET),), snapshots(), dict(cfg, plate_measures="soundex"))


def test_more_than_256_vehicles_and_all_native_evidence_equal_independent_threshold():
    from mediator.resolve import confusion_distance

    # The weighted-distance index path at scale (a config option; no longer the default).
    cfg = load_config(ROOT) | WEIGHTED
    plates = tuple(
        f"ZZ0AAA{i:04d}"
        for i in range(10000)
        if sum(a != b for a, b in zip(f"{i:04d}", "0001", strict=True)) <= 2
    )[:300]
    snaps = (
        make_snapshot(
            "rto",
            [("registration", {"registration_mark": p}, {"registration_mark": p}) for p in plates],
        ),
        make_snapshot(
            "anpr",
            [("plate_reads", {"read_id": i}, {"plate_text": p}) for i, p in enumerate(plates[:5])],
        ),
    )
    result = rank_all((QueryInput(text="ZZ0AAA0001"),), snaps, cfg)
    assert {c.plate.comparison for c in result.candidates} == set(plates)
    assert len(result.candidates) > 256
    for c in result.candidates:
        actual = {
            result.records[i].plate.record.relation + ":" + str(result.records[i].plate.record.key)
            for i in ids(result, c)
        }
        expected = {
            r.plate.record.relation + ":" + str(r.plate.record.key)
            for r in result.records
            if confusion_distance(c.plate.comparison, r.plate.comparison) <= 2 + 1e-9
        }
        assert actual == expected


def test_directional_scorers_and_published_edit_settings_are_not_silently_reinterpreted():
    import pytest

    from record_match.measures import ratcliff_obershelp
    from record_match.scoring import Scorer

    cfg = dict(
        load_config(ROOT),
        plate_measures="ratcliff_obershelp",
        plate_weights="1",
        eligibility="similarity",
        min_similarity=0,
    )
    scorer = Scorer(cfg, ("TIDE", "DIET"), ())
    for a, b in (("TIDE", "DIET"), ("DIET", "TIDE")):
        assert scorer.eligible(a, b).similarity == ratcliff_obershelp(a, b).value
    with pytest.raises(ValueError, match="unit insertion"):
        Scorer(dict(load_config(ROOT), edit_cost=2), ("A",), ())
    changed = Scorer(
        dict(load_config(ROOT), **WEIGHTED, ocr_pairs="XQ", ocr_substitution_cost=0.2),
        ("X", "Q"),
        (),
    )
    assert changed.eligible("X", "Q").distance == pytest.approx(0.2)
