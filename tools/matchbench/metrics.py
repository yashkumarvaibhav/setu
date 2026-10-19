"""Per-query evaluation (mirrors record_match.five.rank_all), metrics and cluster bootstrap.

Forward ranks registered vehicles only (top-1 is measured on vehicles). Reverse ranks every
native record except the anchor's own RTO rows. Ranking uses the live formula:
weight_plate x plate similarity + sum(weight x context similarity), ties broken by
similarity, comparison string, source, relation and native key, as rank_all does.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import ceil, floor, isnan
from random import Random
from typing import Any

from matchbench.corpus import Query, Universe
from matchbench.methods import Policy, Scores
from record_match.five import FIELDS
from record_match.rank import comparison
from record_match.scoring import Scorer

KS = (1, 3, 10)


@dataclass(frozen=True)
class Outcome:
    query: str
    cluster: str
    direction: str
    expected: frozenset[int]
    ranked: tuple[int, ...]
    scores: tuple[float, ...]
    tied_top: bool


def eligible(policy: Policy, threshold: float, similarity: float, other: float) -> bool:
    if isnan(similarity):
        return False
    if policy.kind == "distance":
        return not isnan(other) and other <= threshold
    if policy.kind == "count":
        return other >= threshold
    return similarity >= threshold


def loosest(policy: Policy) -> float:
    return max(policy.grid) if policy.kind == "distance" else min(policy.grid)


class Context:
    """Context similarity with the live Scorer's context measures and weights; cached."""

    def __init__(self, config: Mapping[str, Any]):
        self.config = config
        self.scorer = Scorer(dict(config), (), ())
        self.weights = {f: float(config.get("weight_" + f, 0.05)) for f in FIELDS}
        self.cache: dict[tuple[tuple[tuple[str, str], ...], int], float] = {}

    def supplied(self, query: Query, universe: Universe) -> dict[str, str]:
        if query.direction == "reverse":
            anchor = next(
                r
                for r in universe.records
                if r.vehicle and r.comparison in {comparison(t) for t in query.texts}
            )
            return dict(anchor.context)
        if query.read_id is None:
            return {}
        read = universe.read(query.read_id)
        return dict(read.context) if read else {}

    def score(self, supplied: Mapping[str, str], universe: Universe, index: int) -> float:
        key = (tuple(sorted(supplied.items())), index)
        if key not in self.cache:
            right = universe.records[index].context
            total = 0.0
            parts = []
            for field in FIELDS:
                left, value = supplied.get(field), right.get(field)
                if left and value:
                    parts.append(
                        self.weights[field]
                        * self.scorer.score(left, value, context=True).similarity
                    )
            total = sum(parts)
            self.cache[key] = total
        return self.cache[key]


def matches(
    query: Query, universe: Universe, scores: Scores, policy: Policy, threshold: float
) -> dict[int, tuple[float, float, str]]:
    """record index -> best (similarity, distance-or-count, input) over eligible inputs."""
    best: dict[int, tuple[float, float, str]] = {}
    vehicles = universe.vehicle_set if query.direction == "forward" else None
    for text in query.texts:
        q = comparison(text)
        sims, others = scores.rows[q]
        for i, value in enumerate(scores.values):
            if vehicles is not None and value not in vehicles:
                continue
            s, o = sims[i], others[i]
            if not eligible(policy, threshold, s, o):
                continue
            for record in universe.by_value[value]:
                if record in query.excluded:
                    continue
                if query.direction == "forward" and not universe.records[record].vehicle:
                    continue
                held = best.get(record)
                if held is None or (-s, text) < (-held[0], held[2]):
                    best[record] = (s, o, text)
    return best


def rank(
    query: Query,
    universe: Universe,
    found: Mapping[int, tuple[float, float, str]],
    config: Mapping[str, Any],
    context: Context | None,
) -> list[tuple[int, float, float, float]]:
    """(record, rank score, similarity, distance-or-count) in the live display order."""
    weight = float(config.get("weight_plate", 0.75))
    supplied = context.supplied(query, universe) if context else {}
    rows = []
    for i, (s, o, _) in found.items():
        score = weight * s + context.score(supplied, universe, i) if context else s
        rows.append((i, score, s, o))
    rows.sort(key=lambda r: (-r[1], -r[2], *universe.records[r[0]].order))
    return rows


def outcome(query: Query, rows: Sequence[tuple[int, float, float, float]]) -> Outcome:
    tied = len(rows) > 1 and abs(rows[0][1] - rows[1][1]) < 1e-12
    return Outcome(
        query.id,
        query.cluster,
        query.direction,
        query.expected,
        tuple(r[0] for r in rows),
        tuple(r[1] for r in rows),
        tied,
    )


def evaluate(
    query: Query,
    universe: Universe,
    scores: Scores,
    policy: Policy,
    threshold: float,
    config: Mapping[str, Any],
    *,
    context: Context | bool | None = True,
) -> Outcome:
    held = Context(config) if context is True else context or None
    found = matches(query, universe, scores, policy, threshold)
    return outcome(query, rank(query, universe, found, config, held))


def sweep(
    query: Query,
    universe: Universe,
    scores: Scores,
    policy: Policy,
    thresholds: Iterable[float],
    config: Mapping[str, Any],
    context: Context | None,
) -> dict[float, Outcome]:
    """One ranking at the loosest grid point, filtered per threshold (single-input queries)."""
    if len(query.texts) != 1:
        return {
            t: outcome(
                query,
                rank(query, universe, matches(query, universe, scores, policy, t), config, context),
            )
            for t in thresholds
        }
    rows = rank(
        query,
        universe,
        matches(query, universe, scores, policy, loosest(policy)),
        config,
        context,
    )
    return {
        t: outcome(query, [r for r in rows if eligible(policy, t, r[2], r[3])]) for t in thresholds
    }


# ── Metrics ─────────────────────────────────────────────────────────────────

COUNTS = (
    "queries",
    "tp",
    "fp",
    "fn",
    "with_expected",
    "top1_hits",
    "no_match_queries",
    "no_match_fp",
    "tied",
    "returned",
    "expected_total",
    "query_f1_sum",
    *(f"hits_at_{k}" for k in KS),
)


def query_f1(o: Outcome) -> float:
    """Per-query F1; an empty expected set answered with nothing scores 1."""
    got = set(o.ranked)
    tp = len(got & o.expected)
    denominator = 2 * tp + len(got - o.expected) + len(o.expected - got)
    return 2 * tp / denominator if denominator else 1.0


def counts(outcomes: Iterable[Outcome]) -> dict[str, Any]:
    c: dict[str, Any] = dict.fromkeys(COUNTS, 0)
    for o in outcomes:
        got = set(o.ranked)
        c["queries"] += 1
        c["query_f1_sum"] += query_f1(o)
        c["tp"] += len(got & o.expected)
        c["fp"] += len(got - o.expected)
        c["fn"] += len(o.expected - got)
        c["returned"] += len(o.ranked)
        c["tied"] += o.tied_top
        if o.expected:
            c["with_expected"] += 1
            c["expected_total"] += len(o.expected)
            c["top1_hits"] += bool(o.ranked) and o.ranked[0] in o.expected
            for k in KS:
                c[f"hits_at_{k}"] += len(set(o.ranked[:k]) & o.expected)
        else:
            c["no_match_queries"] += 1
            c["no_match_fp"] += bool(o.ranked)
    return c


def _ratio(a: float, b: float, empty: float = 0.0) -> float:
    return a / b if b else empty


def stats(c: Mapping[str, Any]) -> dict[str, Any]:
    precision = _ratio(c["tp"], c["tp"] + c["fp"], 1.0)
    recall = _ratio(c["tp"], c["tp"] + c["fn"], 1.0)
    return {
        "precision": precision,
        "recall": recall,
        "f1": _ratio(2 * c["tp"], 2 * c["tp"] + c["fp"] + c["fn"], 1.0),
        "query_f1": _ratio(c["query_f1_sum"], c["queries"]),
        "top1": _ratio(c["top1_hits"], c["with_expected"]),
        "recall_at": {str(k): _ratio(c[f"hits_at_{k}"], c["expected_total"]) for k in KS},
        "no_match_false_positive_rate": _ratio(c["no_match_fp"], c["no_match_queries"]),
        "ambiguity_rate": _ratio(c["tied"], c["queries"]),
        "mean_returned": _ratio(c["returned"], c["queries"]),
    }


def summarize(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    c = counts(outcomes)
    return {
        **c,
        **stats(c),
        "clusters": len({o.cluster for o in outcomes}),
    }


def _value(c: Mapping[str, Any], stat: str) -> float:
    s = stats(c)
    if stat.startswith("recall_at_"):
        return float(s["recall_at"][stat.removeprefix("recall_at_")])
    return float(s[stat])


def _by_cluster(outcomes: Iterable[Outcome]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[Outcome]] = {}
    for o in outcomes:
        grouped.setdefault(o.cluster, []).append(o)
    return {k: counts(v) for k, v in sorted(grouped.items())}


def _sum(parts: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    total: dict[str, Any] = dict.fromkeys(COUNTS, 0)
    for p in parts:
        for k in COUNTS:
            total[k] += p[k]
    return total


def _interval(values: list[float]) -> tuple[float, float]:
    values.sort()
    n = len(values) - 1
    return values[floor(0.025 * n)], values[ceil(0.975 * n)]


def bootstrap(
    outcomes: Sequence[Outcome], stat: str, *, resamples: int = 2000, seed: int = 68
) -> dict[str, Any]:
    """95% percentile interval, resampling whole clusters (entities) with replacement."""
    clusters = _by_cluster(outcomes)
    keys = list(clusters)
    rng = Random(seed)
    values = [
        _value(_sum(clusters[k] for k in rng.choices(keys, k=len(keys))), stat)
        for _ in range(resamples)
    ]
    low, high = _interval(values)
    return {"low": low, "high": high, "n_clusters": len(keys), "resamples": resamples}


def paired_difference(
    left: Sequence[Outcome],
    right: Sequence[Outcome],
    stat: str,
    *,
    resamples: int = 2000,
    seed: int = 68,
) -> dict[str, Any]:
    """left - right on the same queries; the same cluster draw scores both methods."""
    a, b = _by_cluster(left), _by_cluster(right)
    if set(a) != set(b):
        raise ValueError("paired comparison needs the same clusters")
    keys = list(a)
    rng = Random(seed)
    diffs = []
    for _ in range(resamples):
        draw = rng.choices(keys, k=len(keys))
        diffs.append(
            _value(_sum(a[k] for k in draw), stat) - _value(_sum(b[k] for k in draw), stat)
        )
    low, high = _interval(diffs)
    difference = _value(_sum(a.values()), stat) - _value(_sum(b.values()), stat)
    return {
        "difference": difference,
        "low": low,
        "high": high,
        "separable": low > 0 or high < 0,
        "n_clusters": len(keys),
        "resamples": resamples,
    }
