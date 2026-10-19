"""SETU-0068 benchmark: integrity, predeclared methods, metrics, selection and freezing.

The benchmark library lives in tools/matchbench (outside the runtime image). These tests
use hand-built cases and the 15-vehicle validation smoke subset; the full runs are the
CLI's job and their committed outputs are pinned at the end of this file.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from matchbench import corpus, methods, metrics, selection  # noqa: E402

from common.records import QueryContext, QueryInput  # noqa: E402
from record_match.five import rank_all  # noqa: E402
from record_match.rank import load_config  # noqa: E402

RESULTS = ROOT / "benchmarks/part-b/match-v1"


@pytest.fixture(scope="module")
def manifest() -> dict:
    return corpus.load_manifest(ROOT)


@pytest.fixture(scope="module")
def smoke(manifest: dict) -> corpus.Universe:
    ids = json.loads((ROOT / "benchmarks/part-b/v1/smoke.json").read_text())["entities"]
    return corpus.build_universe(manifest, "validation", entities=frozenset(ids))


# ── Integrity ────────────────────────────────────────────────────────────────


def test_committed_artifacts_pass_every_integrity_check(manifest: dict) -> None:
    report = corpus.verify(ROOT)
    names = {c["name"] for c in report["checks"]}
    assert {
        "checksums",
        "regenerated_native_hash",
        "split_membership",
        "entity_disjoint",
        "hard_negative_coverage",
        "no_match_queries",
        "label_isolation_snapshots",
        "label_isolation_imports",
    } <= names
    assert all(c["ok"] for c in report["checks"]), report
    assert report["counts"]["validation"]["entities"] == 50
    assert report["counts"]["test"]["entities"] == 48


def test_checksum_tamper_is_refused(tmp_path: Path) -> None:
    copy = tmp_path / "benchmarks/part-b/v1"
    shutil.copytree(ROOT / "benchmarks/part-b/v1", copy)
    data = json.loads((copy / "test.json").read_text())
    data["entities"] = data["entities"][:-1]
    (copy / "test.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    with pytest.raises(corpus.IntegrityError, match="checksum"):
        corpus.check_checksums(copy)


def test_overlapping_splits_and_split_crossing_negatives_are_refused(manifest: dict) -> None:
    bad = json.loads(json.dumps(manifest))
    moved = next(e for e in bad["entities"] if e["cohort"] == "close_negative")
    moved["split"] = "test" if moved["split"] == "validation" else "validation"
    with pytest.raises(corpus.IntegrityError, match="hard negative"):
        corpus.check_entities(bad)
    bad = json.loads(json.dumps(manifest))
    bad["entities"][1]["records"].append(bad["entities"][0]["records"][0])
    with pytest.raises(corpus.IntegrityError, match="disjoint"):
        corpus.check_entities(bad)


def test_split_universes_hold_no_other_split_rows_and_no_labels(manifest: dict) -> None:
    validation = corpus.build_universe(manifest, "validation")
    test = corpus.build_universe(manifest, "test")
    assert not {r.entity for r in validation.records} & {r.entity for r in test.records} - {None}
    for universe in (validation, test):
        assert {r.entity for r in universe.records} - {None} == {
            e["id"] for e in manifest["entities"] if e["split"] == universe.split
        }
        corpus.check_snapshot_isolation(universe, manifest)
    # Part A's dense sequential block is present as real distractors in both universes.
    assert sum(r.vehicle and r.entity is None for r in validation.records) == 500


def test_queries_cover_both_directions_negatives_and_no_match(manifest: dict) -> None:
    universe = corpus.build_universe(manifest, "validation")
    queries = corpus.queries(universe, manifest)
    forward = [q for q in queries if q.direction == "forward"]
    reverse = [q for q in queries if q.direction == "reverse"]
    assert {q.cohort for q in forward} >= set(manifest["cohort_sizes"]) - {"cornerstone"}
    assert sum(q.cohort == "no_match" for q in forward) == 4
    orphans = [q for q in forward if q.cohort == "orphan"]
    assert orphans and all(not q.expected for q in orphans)
    noisy = next(q for q in forward if q.texts == ("ZZOABA006O",))
    assert noisy.read_id == 900060 and noisy.source == "anpr"
    assert [universe.records[i].raw for i in noisy.expected] == ["ZZ-0A-BA-0060"]
    # Reverse queries come from RTO anchors; the anchor's own rows are excluded, not scored.
    assert len(reverse) == sum(
        e["split"] == "validation" and e["cohort"] != "orphan" for e in manifest["entities"]
    )
    for q in reverse:
        assert q.expected and not q.expected & q.excluded
        assert all(universe.records[i].source != "rto" for i in q.expected)
    negatives = {i for pair in manifest["hard_negatives"] for i in pair}
    assert negatives & {q.cluster for q in reverse}


# ── Predeclared methods ─────────────────────────────────────────────────────


def test_every_named_baseline_and_combination_is_predeclared() -> None:
    ids = {m.id for m in methods.METHODS}
    assert {
        "exact_part_a",
        "weighted_part_a",
        "levenshtein",
        "weighted_levenshtein",
        "jaro",
        "jaro_winkler",
        "overlap_q2",
        "jaccard_q2",
        "jaccard_q3",
        "dice_q2",
        "dice_q3",
        "tfidf_cosine",
        "ratcliff_obershelp",
        "plate_soundex",
    } <= ids
    combos = [m for m in methods.METHODS if m.group == "combination"]
    assert 2 <= len(combos) <= 5
    for method in methods.METHODS:
        # Hand-set constants only: weights are literal fractions that sum to one.
        assert abs(sum(w for _, w in method.components) - 1) < 1e-12
        assert method.policies and all(p.grid == tuple(sorted(p.grid)) for p in method.policies)
    assert methods.plan_digest() == methods.plan_digest()


def test_component_values_follow_the_measure_library_and_part_a() -> None:
    q, v = "ZZOABA006O", "ZZ0ABA0060"
    docs = (q, v, "ZZ0AAA0060")
    values = methods.components(("weighted_levenshtein", "levenshtein"), [q], [v], docs)
    assert values["weighted_levenshtein"][q, v].distance == pytest.approx(0.6)
    assert values["levenshtein"][q, v].distance == 2
    part_a = methods.components(("weighted_part_a", "exact_part_a"), [q, "2Z0ABA0060"], [v], docs)
    assert part_a["weighted_part_a"][q, v].distance == pytest.approx(0.6)
    # Part A blocks on length and the leading state code: prefix damage is never compared.
    assert part_a["weighted_part_a"]["2Z0ABA0060", v].value is None
    assert part_a["exact_part_a"][q, v].value == 0.0
    soundex = methods.components(("plate_soundex",), ["ZZ0ABA0061"], [v], docs)
    # Every digit run is literal, so a one-digit change breaks the code.
    assert soundex["plate_soundex"]["ZZ0ABA0061", v].value == 0.0


# ── Metrics on hand-built outcomes ──────────────────────────────────────────


def _outcome(qid, cluster, expected, ranked, direction="forward"):
    return metrics.Outcome(
        query=qid,
        cluster=cluster,
        direction=direction,
        expected=frozenset(expected),
        ranked=tuple(ranked),
        scores=tuple(1.0 - 0.1 * i for i in range(len(ranked))),
        tied_top=False,
    )


def test_pair_metrics_topk_no_match_and_ambiguity_are_exact() -> None:
    outcomes = [
        _outcome("a", "e1", {1}, [1, 2]),  # hit at 1, one false positive
        _outcome("b", "e1", {1}, [3, 1]),  # hit at 2
        _outcome("c", "e2", {4}, []),  # miss
        _outcome("d", "nm", set(), [5]),  # no-match false positive
        _outcome("e", "nm2", set(), []),
    ]
    tied = metrics.Outcome("f", "e3", "forward", frozenset({7}), (7, 8), (0.5, 0.5), True)
    s = metrics.summarize([*outcomes, tied])
    assert (s["tp"], s["fp"], s["fn"]) == (3, 4, 1)
    assert s["precision"] == pytest.approx(3 / 7) and s["recall"] == pytest.approx(3 / 4)
    assert s["f1"] == pytest.approx(2 * 3 / (2 * 3 + 4 + 1))
    assert s["top1"] == pytest.approx(2 / 4) and s["recall_at"]["3"] == pytest.approx(3 / 4)
    assert s["no_match_queries"] == 2 and s["no_match_false_positive_rate"] == 0.5
    assert s["ambiguity_rate"] == pytest.approx(1 / 6)
    assert s["queries"] == 6 and s["clusters"] == 5


def test_cluster_bootstrap_is_deterministic_and_brackets_the_point() -> None:
    outcomes = [_outcome(str(i), f"e{i % 7}", {i}, [i] if i % 3 else [i + 100]) for i in range(40)]
    one = metrics.bootstrap(outcomes, "f1", resamples=400, seed=68)
    two = metrics.bootstrap(outcomes, "f1", resamples=400, seed=68)
    assert one == two
    point = metrics.summarize(outcomes)["f1"]
    assert one["low"] <= point <= one["high"] and one["n_clusters"] == 7
    paired = metrics.paired_difference(outcomes, outcomes, "f1", resamples=200, seed=68)
    assert paired["difference"] == 0 and paired["low"] == 0 == paired["high"]
    assert paired["separable"] is False


# ── Selection rule ──────────────────────────────────────────────────────────


def test_threshold_plateau_median_and_stricter_tie() -> None:
    grid = [(0.5, 0.80), (0.6, 0.90), (0.7, 0.90), (0.8, 0.90), (0.9, 0.85)]
    assert selection.plateau_threshold(grid) == 0.7
    assert selection.plateau_threshold([(1.0, 0.9), (2.0, 0.9)], stricter="low") == 1.0
    assert selection.plateau_threshold([(0.5, 0.9), (0.6, 0.9)], stricter="high") == 0.6


def _row(method, score, top1=0.9, nomatch=0.0, blocked=False, single=True):
    return selection.Candidate(
        method=method,
        policy="similarity",
        threshold=0.8,
        primary=score,
        top1=top1,
        no_match_fp=nomatch,
        lossless_index=blocked,
        single_measure=single,
    )


def test_selection_ties_within_margin_and_breaks_them_in_declared_order() -> None:
    rows = [
        _row("a", 0.950, top1=0.90),
        _row("b", 0.945, top1=0.95),
        _row("c", 0.900, top1=1.00),
    ]
    chosen = selection.choose(rows)
    assert chosen.method == "b" and {r.method for r in chosen.tied} == {"a", "b"}
    assert chosen.deciding == "top1"
    rows = [_row("a", 0.95, blocked=False), _row("b", 0.95, blocked=True)]
    assert selection.choose(rows).method == "b"
    rows = [_row("a", 0.95, single=False, blocked=True), _row("b", 0.95, blocked=True)]
    assert selection.choose(rows).deciding == "single_measure"
    assert selection.choose([_row("only", 0.5)]).deciding == "primary"


# ── Agreement with the live ranker ─────────────────────────────────────────


@pytest.mark.parametrize(
    "config",
    [
        {
            "plate_measures": "weighted_levenshtein",
            "plate_weights": "1",
            "eligibility": "distance",
            "max_distance": 2.0,
        },
        {
            "plate_measures": "weighted_levenshtein,jaro_winkler",
            "plate_weights": "0.5,0.5",
            "eligibility": "similarity",
            "min_similarity": 0.85,
        },
    ],
)
def test_benchmark_ranking_equals_rank_all_on_the_smoke_subset(
    smoke: corpus.Universe, manifest: dict, config: dict
) -> None:
    cfg = load_config(ROOT) | config
    method, policy, threshold = methods.from_config(cfg)
    queries = [q for q in corpus.queries(smoke, manifest) if q.direction == "forward"][:12]
    scores = methods.score_method(method, smoke, queries)
    for query in queries:
        outcome = metrics.evaluate(query, smoke, scores, policy, threshold, cfg)
        live = rank_all(
            tuple(QueryInput(text=t) for t in query.texts),
            smoke.snapshots,
            cfg,
            context=QueryContext(read_id=query.read_id),
        )
        vehicles = [
            (corpus.locator(c.plate.record), round(c.rank_score, 12))
            for c in live.candidates
            if c.identity_kind == "vehicle"
        ]
        mine = [
            (smoke.records[i].locator, round(s, 12))
            for i, s in zip(outcome.ranked, outcome.scores, strict=True)
        ]
        assert mine == vehicles, query.id


# ── Frozen selection and the single held-out run ───────────────────────────


def test_live_config_is_the_frozen_selection() -> None:
    frozen = json.loads((RESULTS / "selection.json").read_text())
    live = load_config(ROOT)
    for key, value in frozen["live_config"].items():
        assert live[key] == value, key
    method, policy, threshold = methods.from_config(live)
    assert (method.id, policy.kind, threshold) == (
        frozen["method"],
        frozen["policy"],
        frozen["threshold"],
    )
    digest = hashlib.sha256((RESULTS / "selection.json").read_bytes()).hexdigest()
    test = json.loads((RESULTS / "test.json").read_text())
    assert test["freeze_sha256"] == digest
    assert test["selection"]["method"] == frozen["method"]
    assert (
        frozen["validation_sha256"]
        == hashlib.sha256((RESULTS / "validation.json").read_bytes()).hexdigest()
    )


def test_held_out_run_refuses_to_repeat_or_run_unfrozen(tmp_path: Path) -> None:
    from matchbench import run

    with pytest.raises(run.FreezeError, match="selection"):
        run.guard_test(tmp_path)
    (tmp_path / "selection.json").write_text("{}")
    (tmp_path / "test.json").write_text("{}")
    with pytest.raises(run.FreezeError, match="already"):
        run.guard_test(tmp_path)


def test_committed_results_show_counts_intervals_and_every_method() -> None:
    test = json.loads((RESULTS / "test.json").read_text())
    ids = {m.id for m in methods.METHODS}
    assert {row["method"] for row in test["headline"]} == ids
    for row in test["headline"]:
        for direction in ("forward", "reverse"):
            block = row[direction]
            assert block["queries"] > 0 and block["clusters"] > 0
            assert block["ci"]["f1"]["low"] <= block["f1"] <= block["ci"]["f1"]["high"]
    assert test["counts"]["entities"] == 48
    assert {"plate_only_vs_context", "blocking_vs_exhaustive", "ocr"} <= set(test["ablations"])
    assert {"noise_family", "source", "context"} <= set(test["slices"])
