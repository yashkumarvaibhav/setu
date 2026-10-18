"""SETU-0066: whole-result equality in both directions, traces and fallback."""

import json
from pathlib import Path

import pytest
from blocking_cases import independent_edit, small_strings

from common.records import make_snapshot
from mediator.resolve import OCR_SUBSTITUTIONS, confusion_distance
from record_match.blocking import EditIndex, union_candidates, verify_candidates
from record_match.bounded import bounded_edit_tenths
from record_match.measures import jaro, ratcliff_obershelp
from record_match.rank import load_config, rank_vehicles

ROOT = Path(__file__).resolve().parents[2]


def rto(plates):
    return make_snapshot(
        "rto",
        [("registration", {"registration_mark": p}, {"registration_mark": p}) for p in plates],
    )


def anpr(plates):
    return make_snapshot(
        "anpr", [("plate_reads", {"read_id": i}, {"plate_text": p}) for i, p in enumerate(plates)]
    )


def semantics(result):
    return tuple(
        c.model_dump(exclude={"retrieval_channel", "anpr"})
        | {"anpr": [e.model_dump(exclude={"retrieval_channel"}) for e in c.anpr]}
        for c in result
    )


def test_unproved_jaro_ratcliff_ensemble_unions_exhaustively() -> None:
    values = ("MARTHA", "MARHTA", "DWAYNE", "", "ZZOAAAOOO1", "ZZ0AAA0001")
    index = EditIndex(values)
    proven = index.candidates("MARTHA", 0)
    merged = union_candidates((proven, None), len(values))
    assert merged.ids == frozenset(range(len(values)))
    assert merged.trace.fallback_reason == "unproved scorer or ensemble: exhaustive verification"
    for scorer in (jaro, ratcliff_obershelp):
        for query in values:
            full = {i for i, v in enumerate(values) if scorer(query, v).value >= 0.7}
            verified = verify_candidates(
                merged,
                lambda i, scorer=scorer, query=query: scorer(query, values[i]).value,
                lambda value: value >= 0.7,
            )
            assert verified.ids == full
            assert verified.trace.verified == len(values)
            assert verified.trace.verification_ms >= 0
    # No component cutoff is implied by an arbitrary weighted/context ensemble.
    for query in values:

        def ensemble(i, query=query):
            return (
                0.4 * jaro(query, values[i]).value
                + 0.6 * ratcliff_obershelp(query, values[i]).value
            )

        assert verify_candidates(merged, ensemble, lambda score: score > 0.8).ids == frozenset(
            i for i in range(len(values)) if ensemble(i) > 0.8
        )
    assert not verify_candidates(merged, lambda i: None, lambda score: True).ids
    assert union_candidates((), len(values)).ids == merged.ids
    other = index.candidates("DWAYNE", 0)
    assert union_candidates((proven, other), len(values)).ids == proven.ids | other.ids
    with pytest.raises(ValueError):
        union_candidates((proven,), 2)


def test_banded_integer_verifier_matches_independent_grid_at_every_budget() -> None:
    for a in small_strings(length=4):
        for b in small_strings(length=3):
            truth = independent_edit(a, b, 0.3)
            for budget in (0, 3, 6, 9, 10, 19, 20, 30):
                actual = bounded_edit_tenths(a, b, budget, OCR_SUBSTITUTIONS)
                assert actual == (round(truth * 10) if truth <= budget / 10 else None), (
                    a,
                    b,
                    budget,
                )


def test_both_ranking_directions_preserve_duplicate_reads_and_context() -> None:
    regs = rto(("ZZ0AAA0001", "ZZ0AAA0002", "ZZ9XYZ9999", "ZZOAAAOOO1"))
    reads = anpr(("ZZ0AAA0001", "ZZ0AAA0001", "ZZOAAAOOO1", "ZZ9XYZ9999", "", "X"))
    trace = []
    blocked = rank_vehicles("ZZ0AAA0001", regs, reads, load_config(ROOT), trace=trace)
    full = rank_vehicles("ZZ0AAA0001", regs, reads, load_config(ROOT), exhaustive=True)
    assert semantics(blocked) == semantics(full)
    assert {e.plate.record.key["read_id"] for e in blocked[0].anpr} >= {0, 1, 2}
    assert {t.source_id for t in trace} == {"rto", "anpr"}
    assert all(t.config_digest and t.index_ms >= 0 and t.projection_ms >= 0 for t in trace)
    assert sum(t.candidate_pairs for t in trace) < sum(t.possible_pairs for t in trace)
    # Generic short q-gram fallback is disclosed, including its actual verification cost.
    short_trace = []
    rank_vehicles("X", rto(("X", "Y")), anpr(("A", "B")), load_config(ROOT), trace=short_trace)
    assert any(t.fallback_queries and t.verification_ms >= 0 for t in short_trace)


def test_many_matches_above_legacy_limits_equal_exhaustive_scores() -> None:
    plates = tuple(
        f"ZZ0AAA{i:04d}"
        for i in range(10000)
        if confusion_distance("ZZ0AAA0001", f"ZZ0AAA{i:04d}") <= 2
    )[:300]
    regs, reads = rto(plates), anpr(plates[:5] * 3)
    blocked = rank_vehicles("ZZ0AAA0001", regs, reads, load_config(ROOT))
    full = rank_vehicles("ZZ0AAA0001", regs, reads, load_config(ROOT), exhaustive=True)
    assert len(blocked) > 256 and semantics(blocked) == semantics(full)


def test_fresh_rebuild_after_projection_insert_update_delete() -> None:
    regs = rto(("ZZ0AAA0001",))
    first = rank_vehicles("ZZ0AAA0001", regs, anpr(("ZZ0AAA0001", "ZZ9XYZ9999")), load_config(ROOT))
    second = rank_vehicles(
        "ZZ0AAA0001", regs, anpr(("ZZ9XYZ9999", "ZZ0AAA0001")), load_config(ROOT)
    )
    assert first[0].anpr[0].plate.record.key == {"read_id": 0}
    assert second[0].anpr[0].plate.record.key == {"read_id": 1}
    assert not rank_vehicles("ZZ0AAA0001", regs, anpr(("ZZ9XYZ9999",)), load_config(ROOT))[0].anpr


def test_labelled_smoke_all_queries_equal_exhaustive_without_truth_in_runtime() -> None:
    from sources.generator.part_b import generate_part_b
    from sources.generator.part_b_artifacts import _smoke

    corpus = generate_part_b()
    ids = json.loads((ROOT / "benchmarks/part-b/v1/smoke.json").read_text())["entities"]
    native = _smoke(corpus, ids)
    regs = rto(tuple(row["registration_mark"] for row in native["rto"]["registration"]))
    reads = anpr(tuple(row["plate_text"] for row in native["anpr"]["plate_reads"]))
    queries = (
        *tuple(row["plate_text"] for row in native["anpr"]["plate_reads"]),
        "ZZOABA006O",
        "Z0ABA0060",
        "ZZ0ABAX0060",
        "FARAWAY987654321",
    )
    for query in queries:
        blocked = rank_vehicles(query, regs, reads, load_config(ROOT))
        full = rank_vehicles(query, regs, reads, load_config(ROOT), exhaustive=True)
        assert semantics(blocked) == semantics(full), query
