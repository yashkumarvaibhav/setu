"""Benchmark phases: validate (sweep + select + freeze), test (once), dense, ocr.

Deterministic sections (metrics, intervals, selections, examples) are reproducible bit
for bit; timing sections are measurements of this machine and are labelled as such.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.records import QueryContext, QueryInput, content_hash
from matchbench import corpus, methods, metrics, selection
from matchbench.corpus import Query
from matchbench.methods import METHODS, Method, Policy, Scores
from matchbench.metrics import Context, Outcome
from mediator.normalize import canon_vrn
from mediator.resolve import confusion_distance
from record_match.blocking import EditIndex, SetRule, TokenIndex
from record_match.five import rank_all
from record_match.measures import q_grams
from record_match.rank import comparison, load_config

ROOT = corpus.ROOT
RESULTS = ROOT / "benchmarks/part-b/match-v1"
RESAMPLES = 2000
SEED = 68
WORKERS = max(1, min(4, os.cpu_count() or 1))
OCR_PAIRS = ("O0", "I1", "S5", "B8", "Z2")
DENSE_QUERY = "ZZ0AAA0001"
LIVE_INPUT_CAP = 32


class FreezeError(Exception):
    pass


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def environment() -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "system": platform.system(),
        "cpus": os.cpu_count(),
        "workers": WORKERS,
    }


def stricter(policy: Policy) -> str:
    return "low" if policy.kind == "distance" else "high"


def live_index(method: Method, policy: Policy) -> bool:
    """The live runtime has a proved lossless index only for this scorer (scoring.py)."""
    return method.id == "weighted_levenshtein" and policy.kind == "distance"


# ── Evaluation ──────────────────────────────────────────────────────────────


class Split:
    def __init__(self, split: str, manifest: Mapping[str, Any], config: Mapping[str, Any]):
        self.name = split
        self.manifest = manifest
        self.config = config
        self.universe = corpus.build_universe(manifest, split)
        self.queries = corpus.queries(self.universe, manifest)
        self.forward = [q for q in self.queries if q.direction == "forward"]
        self.reverse = [q for q in self.queries if q.direction == "reverse"]
        self.context = Context(config)
        self.scores: dict[str, Scores] = {}

    def score(self, chosen: Sequence[Method], extra: Iterable[Query] = ()) -> None:
        self.scores.update(
            methods.score_all(chosen, self.universe, [*self.queries, *extra], workers=WORKERS)
        )

    def outcomes(
        self,
        method: Method,
        policy: Policy,
        thresholds: Sequence[float],
        queries: Sequence[Query],
        *,
        context: bool = True,
    ) -> dict[float, list[Outcome]]:
        result: dict[float, list[Outcome]] = {t: [] for t in thresholds}
        for query in queries:
            swept = metrics.sweep(
                query,
                self.universe,
                self.scores[method.id],
                policy,
                thresholds,
                self.config,
                self.context if context else None,
            )
            for t, o in swept.items():
                result[t].append(o)
        return result


def primary(forward: Mapping[str, Any], reverse: Mapping[str, Any]) -> float:
    return (float(forward["f1"]) + float(reverse["f1"])) / 2


def block(direction_values: Sequence[str], method: Method, policy: Policy, threshold: float) -> Any:
    """Return (name, lossless, build) where build() -> query -> candidate value set."""
    name = method.id
    if policy.kind == "distance" and name == "weighted_levenshtein":
        index = EditIndex(direction_values, fold_pairs=OCR_PAIRS)
        return (
            "folded q-gram bag (live)",
            True,
            lambda q: {index.values[i] for i in index.candidates(q, threshold).ids},
        )
    if policy.kind == "distance" and name == "levenshtein":
        index = EditIndex(direction_values)
        return (
            "q-gram bag",
            True,
            lambda q: {index.values[i] for i in index.candidates(q, threshold).ids},
        )
    if name == "weighted_part_a":
        return (
            "length + state-code block (Part A)",
            False,
            lambda q: {v for v in direction_values if methods._part_a_block(q, v)},
        )
    if name == "exact_part_a":
        keyed: dict[str, set[str]] = {}
        for v in direction_values:
            keyed.setdefault(canon_vrn(v), set()).add(v)
        return "exact key", True, lambda q: keyed.get(canon_vrn(q), set())
    sets = {"jaccard_q2": ("jaccard", 2), "jaccard_q3": ("jaccard", 3), "dice_q2": ("dice", 2)}
    sets |= {"dice_q3": ("dice", 3), "overlap_q2": ("overlap", 2)}
    if name in sets:
        measure, q = sets[name]
        index = TokenIndex([q_grams(v, q=q) for v in direction_values])
        rule = SetRule(measure, threshold)
        return (
            f"{measure} q={q} size/prefix/position",
            True,
            lambda query: {
                direction_values[i] for i in index.candidates(q_grams(query, q=q), rule).ids
            },
        )
    derived = derived_set_bound(method, policy, threshold)
    if derived:
        measure, bound = derived
        index = TokenIndex([q_grams(v) for v in direction_values])
        rule = SetRule(measure, bound)
        return (
            f"derived {measure} >= {bound:.4f} (offline proof; live verifies exhaustively)",
            True,
            lambda query: {direction_values[i] for i in index.candidates(q_grams(query), rule).ids},
        )
    return "none (exhaustive verification)", True, lambda q: set(direction_values)


def derived_set_bound(method: Method, policy: Policy, threshold: float) -> tuple[str, float] | None:
    """For sum(w_i s_i) >= t with every s_i <= 1, a set component j needs
    s_j >= (t - sum_{i != j} w_i) / w_j. A tiny margin keeps float rounding safe."""
    if method.single or policy.kind != "similarity":
        return None
    for name, weight in method.components:
        if name in ("dice", "jaccard"):
            rest = sum(w for n, w in method.components if n != name)
            bound = (threshold - rest) / weight - 1e-9
            if bound > 0:
                return name, bound
    return None


def blocking(split: Split, method: Method, policy: Policy, threshold: float) -> dict[str, Any]:
    u = split.universe
    out: dict[str, Any] = {}
    for direction, queries, values in (
        ("forward", split.forward, u.vehicle_values),
        ("reverse", split.reverse, u.values),
    ):
        started = time.perf_counter()
        name, lossless, find = block(values, method, policy, threshold)
        build_ms = (time.perf_counter() - started) * 1000
        possible = candidates = true = kept = lost = 0
        scores = split.scores[method.id]
        position = {v: i for i, v in enumerate(scores.values)}
        for query in queries:
            allowed = [
                i
                for v in values
                for i in u.by_value[v]
                if i not in query.excluded and (direction == "reverse" or u.records[i].vehicle)
            ]
            found: set[str] = set()
            for text in query.texts:
                found |= find(comparison(text))
            survivors = {i for i in allowed if u.records[i].comparison in found}
            possible += len(allowed)
            candidates += len(survivors)
            true += len(query.expected)
            kept += len(query.expected & survivors)
            for i in query.expected - survivors:
                value = u.records[i].comparison
                if method.id == "weighted_part_a":
                    # Its own scorer never compares a blocked pair: measure the block's loss
                    # against the same Part A distance computed without the block.
                    lost += any(
                        confusion_distance(comparison(t), value) <= threshold for t in query.texts
                    )
                    continue
                rows = [scores.rows[comparison(t)] for t in query.texts]
                at = position[value]
                lost += any(metrics.eligible(policy, threshold, r[0][at], r[1][at]) for r in rows)
        out[direction] = {
            "index": name,
            "proved_lossless": lossless,
            "possible_pairs": possible,
            "candidate_pairs": candidates,
            "reduction": 1 - candidates / possible if possible else 0.0,
            "true_pairs": true,
            "completeness": kept / true if true else 1.0,
            "blocking_loss": lost,
            "index_build_ms": build_ms,
        }
    return out


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, int(-(-q * len(ordered) // 1)) - 1))]


def latency(
    split: Split, method: Method, policy: Policy, threshold: float, sample: Sequence[Query]
) -> dict[str, Any]:
    """Request-local: index/corpus build + scoring of every surviving value + rank."""
    u = split.universe
    times = []
    for query in sample:
        started = time.perf_counter()
        values = u.vehicle_values if query.direction == "forward" else u.values
        _, _, find = block(values, method, policy, threshold)
        texts = [comparison(t) for t in query.texts]
        survivors = sorted(set().union(*(find(t) for t in texts)))
        tables = methods.components(
            [n for n, _ in method.components], texts, survivors, u.plate_documents
        )
        scores = methods.combine(method, tables)
        found = metrics.matches(query, u, scores, policy, threshold)
        metrics.rank(query, u, found, split.config, Context(split.config))
        times.append((time.perf_counter() - started) * 1000)
    return {
        "n": len(times),
        "p50_ms": percentile(times, 0.5),
        "p95_ms": percentile(times, 0.95),
        "max_ms": max(times),
        "includes": "index build, corpus fit, exhaustive or blocked scoring, context, rank",
    }


def latency_sample(split: Split) -> list[Query]:
    forward = split.forward[:: max(1, len(split.forward) // 30)][:30]
    reverse = split.reverse[:: max(1, len(split.reverse) // 10)][:10]
    return [*forward, *reverse]


def interval_block(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    s = metrics.summarize(outcomes)
    s["ci"] = {
        stat: metrics.bootstrap(outcomes, stat, resamples=RESAMPLES, seed=SEED)
        for stat in ("f1", "query_f1", "precision", "recall", "top1", "recall_at_3")
    }
    return s


def primary_interval(
    forward: Sequence[Outcome], reverse: Sequence[Outcome], other: tuple[Any, Any] | None = None
) -> dict[str, Any]:
    """Primary (mean of the two F1s) with clusters drawn jointly across both directions."""
    from random import Random

    f, r = metrics._by_cluster(forward), metrics._by_cluster(reverse)
    keys = sorted(set(f) | set(r))
    empty = dict.fromkeys(metrics.COUNTS, 0)
    pair = (metrics._by_cluster(other[0]), metrics._by_cluster(other[1])) if other else None

    def value(fc: Mapping[str, Any], rc: Mapping[str, Any], draw: Sequence[str]) -> float:
        a = metrics._sum(fc.get(k, empty) for k in draw)
        b = metrics._sum(rc.get(k, empty) for k in draw)
        return (metrics._value(a, "f1") + metrics._value(b, "f1")) / 2

    rng = Random(SEED)
    values = []
    for _ in range(RESAMPLES):
        draw = rng.choices(keys, k=len(keys))
        v = value(f, r, draw)
        if pair:
            v -= value(pair[0], pair[1], draw)
        values.append(v)
    low, high = metrics._interval(values)
    point = value(f, r, keys) - (value(pair[0], pair[1], keys) if pair else 0)
    out = {"value": point, "low": low, "high": high, "n_clusters": len(keys)}
    if pair:
        out["separable"] = low > 0 or high < 0
    return out


def detailed(
    split: Split,
    method: Method,
    policy: Policy,
    threshold: float,
) -> tuple[dict[str, Any], dict[str, list[Outcome]]]:
    fwd = split.outcomes(method, policy, [threshold], split.forward)[threshold]
    rev = split.outcomes(method, policy, [threshold], split.reverse)[threshold]
    plate_only = split.outcomes(method, policy, [threshold], split.forward, context=False)[
        threshold
    ]
    row = {
        "method": method.id,
        "label": method.label,
        "group": method.group,
        "policy": policy.kind,
        "threshold": threshold,
        "published_threshold": policy.published,
        "live_executable": method.live,
        "single_measure": method.single,
        "live_lossless_index": live_index(method, policy),
        "forward": interval_block(fwd),
        "reverse": interval_block(rev),
        "forward_plate_only": metrics.summarize(plate_only),
        "primary": primary_interval(fwd, rev),
        "blocking": blocking(split, method, policy, threshold),
        "latency": latency(split, method, policy, threshold, latency_sample(split)),
    }
    return row, {"forward": fwd, "reverse": rev, "plate_only": plate_only}


def sweep_table(split: Split) -> list[dict[str, Any]]:
    rows = []
    for method in METHODS:
        for policy in method.policies:
            fwd = split.outcomes(method, policy, policy.grid, split.forward)
            rev = split.outcomes(method, policy, policy.grid, split.reverse)
            for t in policy.grid:
                f, r = metrics.summarize(fwd[t]), metrics.summarize(rev[t])
                rows.append(
                    {
                        "method": method.id,
                        "policy": policy.kind,
                        "threshold": t,
                        "primary": primary(f, r),
                        "forward": {
                            k: f[k] for k in ("precision", "recall", "f1", "query_f1", "top1")
                        },
                        "reverse": {
                            k: r[k] for k in ("precision", "recall", "f1", "query_f1", "top1")
                        },
                        "no_match_false_positive_rate": f["no_match_false_positive_rate"],
                        "forward_mean_returned": f["mean_returned"],
                    }
                )
    return rows


def best_thresholds(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], float]:
    best = {}
    for method in METHODS:
        for policy in method.policies:
            grid = [
                (float(r["threshold"]), float(r["primary"]))
                for r in rows
                if r["method"] == method.id and r["policy"] == policy.kind
            ]
            best[method.id, policy.kind] = selection.plateau_threshold(
                grid, stricter=stricter(policy)
            )
    return best


def slices(split: Split, outs: Mapping[str, Sequence[Outcome]]) -> dict[str, Any]:
    by_id = {q.id: q for q in split.queries}
    plate_only = {o.query: o for o in outs["plate_only"]}

    def group(outcomes: Sequence[Outcome], key: Callable[[Query], str]) -> dict[str, Any]:
        grouped: dict[str, list[Outcome]] = {}
        for o in outcomes:
            grouped.setdefault(key(by_id[o.query]), []).append(o)
        result = {}
        for name, held in sorted(grouped.items()):
            s = metrics.summarize(held)
            p = metrics.summarize([plate_only[o.query] for o in held if o.query in plate_only])
            result[name] = {
                k: s[k]
                for k in (
                    "queries",
                    "clusters",
                    "precision",
                    "recall",
                    "f1",
                    "top1",
                    "recall_at",
                    "no_match_false_positive_rate",
                    "ambiguity_rate",
                    "mean_returned",
                )
            }
            if p["queries"]:
                result[name]["plate_only_top1"] = p["top1"]
                result[name]["plate_only_ambiguity_rate"] = p["ambiguity_rate"]
        return result

    return {
        "noise_family": {
            "forward": group(outs["forward"], lambda q: q.cohort),
            "reverse": group(outs["reverse"], lambda q: q.cohort),
        },
        "source": {"forward": group(outs["forward"], lambda q: q.source)},
        "context": {"forward": group(outs["forward"], lambda q: q.context_state)},
        "plate_text": {
            "forward": group(outs["forward"], lambda q: "noisy" if q.noisy else "clean")
        },
    }


# ── Examples: where each losing method fails on plates ────────────────────


def describe(split: Split, o: Outcome | None, query: Query) -> dict[str, Any]:
    u = split.universe
    truth = [u.records[i].raw for i in sorted(query.expected)]
    if o is None:
        return {}
    top = o.ranked[0] if o.ranked else None
    return {
        "top": u.records[top].raw if top is not None else None,
        "top_correct": top in query.expected if top is not None else False,
        "returned": len(o.ranked),
        "truth_rank": next((n + 1 for n, i in enumerate(o.ranked) if i in query.expected), None),
        "truth": truth,
    }


def plate_value(split: Split, method: Method, query: Query, record: int) -> float | None:
    scores = split.scores[method.id]
    position = {v: i for i, v in enumerate(scores.values)}
    sims, _ = scores.rows[comparison(query.texts[0])]
    value = sims[position[split.universe.records[record].comparison]]
    return None if value != value else round(value, 4)


PREFER = {
    "jaro_winkler": ("prefix_damage", "combined"),
    "jaro": ("prefix_damage", "transposition"),
    "weighted_levenshtein": ("transposition", "combined"),
    "levenshtein": ("ocr_substitution", "prefix_damage"),
    "weighted_part_a": ("prefix_damage", "combined"),
    "plate_soundex": ("ocr_substitution", "insertion"),
    "exact_part_a": ("ocr_substitution", "separators"),
}


def best_wrong(split: Split, method: Method, query: Query) -> tuple[str | None, float | None]:
    scores = split.scores[method.id]
    sims, _ = scores.rows[comparison(query.texts[0])]
    truth = {split.universe.records[i].comparison for i in query.expected}
    best: tuple[float, str] | None = None
    for i, value in enumerate(scores.values):
        candidate = value in split.universe.vehicle_set and value not in truth
        if candidate and sims[i] == sims[i] and (best is None or sims[i] > best[0]):
            best = (sims[i], value)
    return (best[1], round(best[0], 4)) if best else (None, None)


def examples(
    split: Split,
    chosen: tuple[Method, Policy, float],
    rows: Mapping[str, tuple[Method, Policy, float]],
) -> dict[str, Any]:
    """Corpus queries where a losing method fails and the chosen one does not."""
    cm, cp, ct = chosen
    mine = {o.query: o for o in split.outcomes(cm, cp, [ct], split.forward)[ct]}
    mine_rev = {o.query: o for o in split.outcomes(cm, cp, [ct], split.reverse)[ct]}
    by_id = {q.id: q for q in split.queries}
    out: dict[str, Any] = {}
    for key, (method, policy, threshold) in rows.items():
        if (method.id, policy.kind) == (cm.id, cp.kind):
            continue
        prefer = PREFER.get(method.id, ())
        theirs = sorted(
            split.outcomes(method, policy, [threshold], split.forward)[threshold],
            key=lambda o: (
                prefer.index(by_id[o.query].cohort)
                if by_id[o.query].cohort in prefer
                else len(prefer),
            ),
        )
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for o in theirs:
            q = by_id[o.query]
            ok_mine = describe(split, mine[o.query], q)
            ok_theirs = describe(split, o, q)
            if q.expected:
                failed = not ok_theirs["top_correct"] and ok_mine["top_correct"]
                kind = "missed" if not ok_theirs["truth_rank"] else "outranked"
            else:
                failed = bool(o.ranked) and not mine[o.query].ranked
                kind = "false_positive"
            if not failed or q.cohort in seen:
                continue
            seen.add(q.cohort)
            truth_index = min(q.expected) if q.expected else None
            wrong, wrong_similarity = best_wrong(split, method, q)
            found.append(
                {
                    "kind": kind,
                    "query": q.texts[0],
                    "cohort": q.cohort,
                    "source": q.source,
                    "truth": ok_mine["truth"],
                    "method_top": ok_theirs["top"],
                    "method_truth_rank": ok_theirs["truth_rank"],
                    "method_returned": ok_theirs["returned"],
                    "method_truth_similarity": plate_value(split, method, q, truth_index)
                    if truth_index is not None
                    else None,
                    "method_best_wrong": wrong,
                    "method_best_wrong_similarity": wrong_similarity,
                    "chosen_truth_rank": ok_mine["truth_rank"],
                    "chosen_returned": ok_mine["returned"],
                    "chosen_truth_similarity": plate_value(split, cm, q, truth_index)
                    if truth_index is not None
                    else None,
                }
            )
            if len(found) == 2:
                break
        flood = None
        for o in split.outcomes(method, policy, [threshold], split.reverse)[threshold]:
            extra = len(set(o.ranked) - o.expected) - len(
                set(mine_rev[o.query].ranked) - o.expected
            )
            if extra > 0 and (flood is None or extra > flood["extra_false_positives"]):
                q = by_id[o.query]
                flood = {
                    "kind": "reverse_flood",
                    "query": q.texts[0],
                    "cohort": q.cohort,
                    "method_false_positives": len(set(o.ranked) - o.expected),
                    "chosen_false_positives": len(set(mine_rev[o.query].ranked) - o.expected),
                    "extra_false_positives": extra,
                    "expected": len(o.expected),
                }
        published = None
        if policy.published is not None and policy.published != threshold:
            published = reverse_flood(split, method, policy, policy.published, mine_rev, by_id)
        out[key] = {"forward": found, "reverse": flood, "at_published_threshold": published}
    out["plate_soundex_collisions"] = soundex_collisions(split)
    out["jaro_winkler_position"] = winkler_position(split)
    return out


def reverse_flood(
    split: Split,
    method: Method,
    policy: Policy,
    threshold: float,
    mine: Mapping[str, Outcome],
    by_id: Mapping[str, Query],
) -> dict[str, Any] | None:
    worst = None
    for o in split.outcomes(method, policy, [threshold], split.reverse)[threshold]:
        fp = len(set(o.ranked) - o.expected)
        if worst is None or fp > worst["method_false_positives"]:
            worst = {
                "threshold": threshold,
                "query": by_id[o.query].texts[0],
                "method_false_positives": fp,
                "chosen_false_positives": len(set(mine[o.query].ranked) - o.expected),
                "expected": len(o.expected),
            }
    return worst


def winkler_position(split: Split) -> dict[str, Any]:
    """Same one-character error, front versus back: the prefix bonus decides the score."""
    from record_match.measures import MeasureConfig, jaro_winkler

    config = MeasureConfig()
    clean = {e["id"]: comparison(e["clean"]["plate"]) for e in split.manifest["entities"]}

    def one_sub(cohorts: tuple[str, ...], front: bool) -> dict[str, Any] | None:
        for q in split.forward:
            if q.cohort not in cohorts or q.cluster not in clean:
                continue
            a, b = comparison(q.texts[0]), clean[q.cluster]
            diffs = [i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y]
            if len(a) == len(b) and len(diffs) == 1 and (diffs[0] < 2 if front else diffs[0] >= 6):
                result = jaro_winkler(a, b, config=config)
                return {
                    "query": q.texts[0],
                    "truth": b,
                    "position": diffs[0],
                    "jaro": round(result.jaro.value or 0, 4),
                    "jaro_winkler": round(result.value or 0, 4),
                    "prefix": result.prefix_length,
                }
        return None

    return {
        "front": one_sub(("prefix_damage",), True),
        "back": one_sub(("ocr_substitution", "orphan"), False),
    }


def soundex_collisions(split: Split) -> dict[str, Any]:
    """How many distinct registered plates share a plate-Soundex code with another plate."""
    from record_match.measures import MeasureConfig, plate_soundex

    config = MeasureConfig()
    codes: dict[str, list[str]] = {}
    for value in split.universe.vehicle_values:
        codes.setdefault(str(plate_soundex(value, config=config).code), []).append(value)
    shared = {c: v for c, v in codes.items() if len(v) > 1}
    runs: dict[str, set[str]] = {}
    for value in split.universe.vehicle_values:
        series = value[3:6] if len(value) == 10 else ""
        if series.isalpha():
            runs.setdefault(str(plate_soundex(series, config=config).code), set()).add(series)
    example = max(shared.items(), key=lambda kv: (len(kv[1]), kv[0])) if shared else None
    return {
        "registered_plates": len(split.universe.vehicle_values),
        "distinct_codes": len(codes),
        "plates_sharing_a_code": sum(len(v) for v in shared.values()),
        "letter_series": sum(len(v) for v in runs.values()),
        "letter_series_codes": len(runs),
        "letter_series_example": sorted(max(runs.values(), key=len))[:6] if runs else [],
        "largest_group": {"code": example[0], "size": len(example[1]), "plates": example[1][:4]}
        if example
        else None,
    }


# ── Phases ──────────────────────────────────────────────────────────────────


def validate(out: Path, *, ocr: bool = True) -> dict[str, Any]:
    if (out / "test.json").exists():
        raise FreezeError("the held-out test already ran; validation selection is frozen")
    started = time.perf_counter()
    integrity = corpus.verify(ROOT)
    config = load_config(ROOT)
    manifest = corpus.load_manifest(ROOT)
    split = Split("validation", manifest, config)
    split.score(METHODS)
    table = sweep_table(split)
    best = best_thresholds(table)
    rows: dict[str, Any] = {}
    candidates = []
    per: dict[str, tuple[Method, Policy, float]] = {}
    held: dict[str, dict[str, list[Outcome]]] = {}
    for method in METHODS:
        for policy in method.policies:
            t = best[method.id, policy.kind]
            row, held_outcomes = detailed(split, method, policy, t)
            key = f"{method.id}:{policy.kind}"
            rows[key] = row
            held[key] = held_outcomes
            per[key] = (method, policy, t)
            candidates.append(
                selection.Candidate(
                    method=method.id,
                    policy=policy.kind,
                    threshold=t,
                    primary=round(row["primary"]["value"], 12),
                    top1=row["forward"]["top1"],
                    no_match_fp=row["forward"]["no_match_false_positive_rate"],
                    lossless_index=live_index(method, policy),
                    single_measure=method.single,
                )
            )
    choice = selection.choose(candidates)
    chosen = methods.BY_ID[choice.method]
    chosen_policy = next(p for p in chosen.policies if p.kind == choice.policy)
    key = f"{choice.method}:{choice.policy}"
    report = {
        "task": "SETU-0068",
        "phase": "validation",
        "plan": methods.plan(),
        "plan_sha256": methods.plan_digest(),
        "integrity": integrity,
        "counts": {
            "entities": len({e["id"] for e in manifest["entities"] if e["split"] == "validation"}),
            "forward_queries": len(split.forward),
            "reverse_queries": len(split.reverse),
            "universe_records": len(split.universe.records),
            "distinct_values": len(split.universe.values),
        },
        "sweep": table,
        "rows": rows,
        "selection": {
            "method": choice.method,
            "policy": choice.policy,
            "threshold": choice.threshold,
            "deciding": choice.deciding,
            "tied": [f"{c.method}:{c.policy}" for c in choice.tied],
            "candidates": [c.__dict__ for c in sorted(candidates, key=lambda c: -c.primary)],
        },
        "examples": examples(split, (chosen, chosen_policy, choice.threshold), per),
        "slices": slices(split, held[key]),
        "config": {"version": config["version"], "digest": config["digest"]},
        "environment": environment(),
    }
    if ocr:
        report["ocr"] = ocr_arm(split, chosen, chosen_policy, choice.threshold, out, per)
    report["elapsed_s"] = time.perf_counter() - started
    write(out / "validation.json", report)
    frozen = {
        "task": "SETU-0068",
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "method": choice.method,
        "label": chosen.label,
        "policy": choice.policy,
        "threshold": choice.threshold,
        "live_config": methods.to_config(chosen, chosen_policy, choice.threshold)
        if chosen.live
        else None,
        "per_method_thresholds": {k: v[2] for k, v in per.items()},
        # Headline policy per method, chosen on validation (never on test).
        "per_method_policy": {
            m.id: max(
                (p.kind for p in m.policies),
                key=lambda kind: (rows[f"{m.id}:{kind}"]["primary"]["value"], kind == "distance"),
            )
            for m in METHODS
        },
        "deciding": choice.deciding,
        "tied": [f"{c.method}:{c.policy}" for c in choice.tied],
        "validation_primary": rows[key]["primary"],
        "rationale": rationale(rows, key, choice),
        "plan_sha256": methods.plan_digest(),
        "validation_sha256": sha(out / "validation.json"),
    }
    write(out / "selection.json", frozen)
    return frozen


def rationale(rows: Mapping[str, Any], key: str, choice: selection.Choice) -> str:
    row = rows[key]
    order = sorted(rows.values(), key=lambda r: -r["primary"]["value"])
    runner = next(r for r in order if f"{r['method']}:{r['policy']}" != key)
    tied = [t for t in choice.tied if f"{t.method}:{t.policy}" != key]
    text = (
        f"{row['label']} ({row['policy']} {'<=' if row['policy'] == 'distance' else '>='} "
        f"{row['threshold']}) has the best validation primary score "
        f"{row['primary']['value']:.3f} (forward F1 {row['forward']['f1']:.3f}, reverse F1 "
        f"{row['reverse']['f1']:.3f}, forward top-1 {row['forward']['top1']:.3f}). "
        f"Runner-up: {runner['label']} ({runner['policy']}) at "
        f"{runner['primary']['value']:.3f}."
    )
    if tied:
        text += (
            f" Within the {selection.TIE_MARGIN} tie margin: "
            + ", ".join(f"{t.method} ({t.policy}) {t.primary:.3f}" for t in tied)
            + f"; the declared tie-break that decided was '{choice.deciding}'."
        )
    return text


def guard_test(directory: Path) -> dict[str, Any]:
    path = directory / "selection.json"
    if not path.exists():
        raise FreezeError("no frozen selection.json: run validation and freeze first")
    if (directory / "test.json").exists():
        raise FreezeError("the held-out test has already run; it runs exactly once")
    return dict(json.loads(path.read_text()))


def test(directory: Path, *, ocr: bool = True, dry_run: Path | None = None) -> dict[str, Any]:
    """The held-out run. dry_run: exercise this code on VALIDATION into another directory."""
    frozen = guard_test(directory)
    target = dry_run or directory
    split_name = "validation" if dry_run else "test"
    if frozen.get("plan_sha256") != methods.plan_digest():
        raise FreezeError("the predeclared plan changed after freezing")
    if sha(directory / "validation.json") != frozen["validation_sha256"]:
        raise FreezeError("validation.json changed after freezing")
    config = load_config(ROOT)
    if dry_run:
        config = config | dict(frozen["live_config"])  # in memory only; nothing is written
    live, live_policy, live_threshold = methods.from_config(config)
    if (live.id, live_policy.kind, live_threshold) != (
        frozen["method"],
        frozen["policy"],
        frozen["threshold"],
    ):
        raise FreezeError("config/record-matcher.toml does not execute the frozen selection")
    started = time.perf_counter()
    manifest = corpus.load_manifest(ROOT)
    split = Split(split_name, manifest, config)
    split.score(METHODS)
    rows = []
    outs: dict[str, dict[str, list[Outcome]]] = {}
    for method in METHODS:
        for policy in method.policies:
            key = f"{method.id}:{policy.kind}"
            row, held = detailed(split, method, policy, frozen["per_method_thresholds"][key])
            rows.append(row)
            outs[key] = held
    chosen_key = f"{frozen['method']}:{frozen['policy']}"
    for row in rows:
        key = f"{row['method']}:{row['policy']}"
        row["vs_chosen"] = (
            None
            if key == chosen_key
            else primary_interval(
                outs[chosen_key]["forward"],
                outs[chosen_key]["reverse"],
                (outs[key]["forward"], outs[key]["reverse"]),
            )
        )
        row["top1_vs_chosen"] = (
            None
            if key == chosen_key
            else metrics.paired_difference(
                outs[chosen_key]["forward"], outs[key]["forward"], "top1", resamples=RESAMPLES
            )
        )
    chosen = methods.BY_ID[frozen["method"]]
    chosen_policy = next(p for p in chosen.policies if p.kind == frozen["policy"])
    headline = [best_policy(rows, m, frozen["per_method_policy"][m.id]) for m in METHODS]
    report = {
        "task": "SETU-0068",
        "phase": "DRY RUN on validation" if dry_run else "test (held out, single run)",
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "freeze_sha256": sha(directory / "selection.json"),
        "selection": {k: frozen[k] for k in ("method", "label", "policy", "threshold")},
        "counts": {
            "entities": len({e["id"] for e in manifest["entities"] if e["split"] == split_name}),
            "forward_queries": len(split.forward),
            "reverse_queries": len(split.reverse),
            "no_match_queries": sum(q.cohort == "no_match" for q in split.forward),
            "universe_records": len(split.universe.records),
            "distinct_values": len(split.universe.values),
            "clusters": len({q.cluster for q in split.queries}),
        },
        "rows": rows,
        "headline": headline,
        "separation": separation(rows, chosen_key),
        "slices": slices(split, outs[chosen_key]),
        "ablations": {
            "plate_only_vs_context": context_ablation(rows, outs, chosen_key),
            "blocking_vs_exhaustive": exhaustive_ablation(split, config),
        },
        "config": {"version": config["version"], "digest": config["digest"]},
        "environment": environment(),
    }
    if ocr:
        report["ablations"]["ocr"] = ocr_arm(
            split,
            chosen,
            chosen_policy,
            frozen["threshold"],
            target,
            {
                f"{m.id}:{p.kind}": (m, p, frozen["per_method_thresholds"][f"{m.id}:{p.kind}"])
                for m in METHODS
                for p in m.policies
            },
        )
    else:
        report["ablations"]["ocr"] = {"state": "run locally", "reason": "OCR arm skipped"}
    report["elapsed_s"] = time.perf_counter() - started
    write(target / "test.json", report)
    return report


def best_policy(rows: Sequence[Mapping[str, Any]], method: Method, kind: str) -> dict[str, Any]:
    """Headline row per method: the policy that was better on validation (frozen)."""
    row = next(r for r in rows if r["method"] == method.id and r["policy"] == kind)
    return {
        "method": method.id,
        "label": method.label,
        "group": method.group,
        "policy": row["policy"],
        "threshold": row["threshold"],
        "forward": {
            k: row["forward"][k]
            for k in (
                "queries",
                "clusters",
                "precision",
                "recall",
                "f1",
                "query_f1",
                "top1",
                "recall_at",
                "no_match_false_positive_rate",
                "ambiguity_rate",
                "mean_returned",
                "ci",
            )
        },
        "reverse": {
            k: row["reverse"][k]
            for k in (
                "queries",
                "clusters",
                "precision",
                "recall",
                "f1",
                "query_f1",
                "top1",
                "recall_at",
                "ci",
            )
        },
        "primary": row["primary"],
        "vs_chosen": row["vs_chosen"],
        "top1_vs_chosen": row["top1_vs_chosen"],
        "blocking": row["blocking"],
        "latency": row["latency"],
    }


def separation(rows: Sequence[Mapping[str, Any]], chosen_key: str) -> dict[str, Any]:
    better, tied, worse = [], [], []
    for row in rows:
        key = f"{row['method']}:{row['policy']}"
        if key == chosen_key:
            continue
        d = row["vs_chosen"]
        (worse if d["low"] > 0 else better if d["high"] < 0 else tied).append(
            {"method": key, "difference": d["value"], "low": d["low"], "high": d["high"]}
        )
    return {
        "chosen": chosen_key,
        "statistic": "primary (chosen minus method), entity-cluster paired bootstrap, 95%",
        "chosen_separably_better_than": worse,
        "not_separable_from": tied,
        "separably_worse_than": better,
    }


def context_ablation(
    rows: Sequence[Mapping[str, Any]],
    outs: Mapping[str, Mapping[str, Sequence[Outcome]]],
    chosen_key: str,
) -> dict[str, Any]:
    table = {}
    for row in rows:
        key = f"{row['method']}:{row['policy']}"
        a, b = row["forward"], row["forward_plate_only"]
        table[key] = {
            "context_top1": a["top1"],
            "plate_only_top1": b["top1"],
            "context_recall_at_3": a["recall_at"]["3"],
            "plate_only_recall_at_3": b["recall_at"]["3"],
            "context_ambiguity_rate": a["ambiguity_rate"],
            "plate_only_ambiguity_rate": b["ambiguity_rate"],
        }
    held = outs[chosen_key]
    changed = [
        (a.query, a.ranked[:1], b.ranked[:1])
        for a, b in zip(held["forward"], held["plate_only"], strict=True)
        if a.ranked[:1] != b.ranked[:1]
    ]
    return {
        "note": "Context reranks only; eligibility (and so pair P/R/F1) is identical by design.",
        "chosen_top1_changed_queries": len(changed),
        "chosen_top1_changed_by_context": sum(
            bool(a[1]) and a[1][0] in next(o.expected for o in held["forward"] if o.query == a[0])
            for a in changed
        ),
        "chosen_top1_difference": metrics.paired_difference(
            held["forward"], held["plate_only"], "top1", resamples=RESAMPLES
        ),
        "methods": table,
    }


def exhaustive_ablation(split: Split, config: Mapping[str, Any]) -> dict[str, Any]:
    """The live rank_all with its index versus exhaustive verification, same queries."""
    sample = latency_sample(split)
    timing: dict[str, list[float]] = {"indexed": [], "exhaustive": []}
    same = 0
    for query in sample:
        hashes = []
        for mode in ("indexed", "exhaustive"):
            started = time.perf_counter()
            result = rank_all(
                tuple(QueryInput(text=t) for t in query.texts),
                split.universe.snapshots,
                dict(config),
                context=QueryContext(read_id=query.read_id),
                reverse=query.direction == "reverse",
                exhaustive=mode == "exhaustive",
            )
            timing[mode].append((time.perf_counter() - started) * 1000)
            hashes.append(
                content_hash(
                    [
                        (corpus.locator(c.plate.record), c.distance, round(c.rank_score, 12))
                        for c in result.candidates
                    ]
                )
            )
        same += hashes[0] == hashes[1]
    method, policy, _ = methods.from_config(config)
    return {
        "queries": len(sample),
        "identical_results": same,
        "indexed": {
            "p50_ms": percentile(timing["indexed"], 0.5),
            "p95_ms": percentile(timing["indexed"], 0.95),
        },
        "exhaustive": {
            "p50_ms": percentile(timing["exhaustive"], 0.5),
            "p95_ms": percentile(timing["exhaustive"], 0.95),
        },
        "live_index": live_index(method, policy),
        "includes": "rank_all end to end: projection of all five snapshots, index build, "
        "verification, context and evidence construction; no HTTP or serialisation",
    }


# ── OCR arm ─────────────────────────────────────────────────────────────────


def ocr_raw(split: Split, directory: Path) -> dict[str, Any]:
    """Render each labelled ANPR read's image from its truth, run the live OCR pipeline."""
    from ocr.service import run_image
    from sources.generator.plate_images import level_for, render_plate

    path = directory / f"ocr-{split.name}.json"
    cached = json.loads(path.read_text()) if path.exists() else {"reads": {}}
    truth = {e["id"]: e["clean"]["plate"] for e in split.manifest["entities"]}
    reads = cached["reads"]
    for r in split.universe.records:
        if (r.source, r.relation) != ("anpr", "plate_reads") or r.entity is None:
            continue
        read_id = json.loads(r.locator[2])["read_id"]
        image = render_plate(truth[r.entity], read_id)
        digest = hashlib.sha256(image).hexdigest()
        held = reads.get(str(read_id))
        if held and held["image_sha256"] == digest:
            continue
        result = run_image(image)
        reads[str(read_id)] = {
            "entity": r.entity,
            "truth": truth[r.entity],
            "level": level_for(read_id),
            "image_sha256": digest,
            "hypotheses": [h.text for h in result.hypotheses],
            "state": result.state,
            "budget_hit": result.budget_hit,
            "elapsed_ms": result.elapsed_ms,
        }
        write(path, {**cached, "reads": reads})
    import subprocess

    engine = subprocess.run(
        ["tesseract", "--version"], capture_output=True, text=True, check=False
    ).stdout.splitlines()[:1]
    cached = {"split": split.name, "engine": engine, "reads": reads}
    write(path, cached)
    return cached


def ocr_arm(
    split: Split,
    method: Method,
    policy: Policy,
    threshold: float,
    directory: Path,
    others: Mapping[str, tuple[Method, Policy, float]] | None = None,
) -> dict[str, Any]:
    """Typed oracle text vs recorded text vs real OCR of the generated image.

    The chosen method gets intervals; `others` (every method at its frozen threshold)
    gets the same arms as a diagnostic. Neither feeds the selection rule.
    """
    raw = ocr_raw(split, directory)
    queries = {q.read_id: q for q in split.forward if q.read_id is not None}
    arms: dict[str, list[Query]] = {"oracle": [], "recorded": [], "ocr_all": [], "ocr_top1": []}
    levels: dict[str, list[dict[str, Any]]] = {}
    for read, item in sorted(raw["reads"].items(), key=lambda kv: int(kv[0])):
        base = queries.get(int(read))
        if base is None:
            continue
        hyps = list(dict.fromkeys(h for h in item["hypotheses"] if comparison(h)))[:LIVE_INPUT_CAP]
        arms["oracle"].append(replace(base, texts=(item["truth"],), arm="oracle"))
        arms["recorded"].append(replace(base, arm="recorded"))
        arms["ocr_all"].append(replace(base, texts=tuple(hyps), arm="ocr_all"))
        arms["ocr_top1"].append(replace(base, texts=tuple(hyps[:1]), arm="ocr_top1"))
        levels.setdefault(item["level"], []).append(
            {
                "exact_top1": bool(hyps) and comparison(hyps[0]) == item["truth"],
                "exact_any": item["truth"] in {comparison(h) for h in hyps},
                "no_read": not hyps,
            }
        )
    extra = [q for arm in arms.values() for q in arm if q.texts]
    every = {method.id: method} | {m.id: m for m, _, _ in (others or {}).values()}
    split.score(list(every.values()), extra)
    out: dict[str, Any] = {
        "method": method.id,
        "policy": policy.kind,
        "threshold": threshold,
        "engine": raw["engine"],
        "reads": len(arms["oracle"]),
        "selection": "all distinct hypotheses, as the live UI pre-selects them (cap 32)",
        "arms": {},
        "ocr_text_by_level": {
            level: {
                "reads": len(v),
                "exact_top1": sum(x["exact_top1"] for x in v),
                "exact_any": sum(x["exact_any"] for x in v),
                "no_read": sum(x["no_read"] for x in v),
            }
            for level, v in sorted(levels.items())
        },
    }

    def run_arm(held: Sequence[Query], m: Method, p: Policy, t: float) -> list[Outcome]:
        outcomes = []
        for q in held:
            if not q.texts:
                outcomes.append(Outcome(q.id, q.cluster, "forward", q.expected, (), (), False))
                continue
            outcomes.append(
                metrics.evaluate(
                    q, split.universe, split.scores[m.id], p, t, split.config, context=split.context
                )
            )
        return outcomes

    out["methods"] = {}
    for key, (m, p, t) in (others or {}).items():
        out["methods"][key] = {}
        for name, held in arms.items():
            summary = metrics.summarize(run_arm(held, m, p, t))
            out["methods"][key][name] = {
                k: summary[k] for k in ("queries", "top1", "recall", "precision", "f1")
            }
    for name, held in arms.items():
        s = interval_block(run_arm(held, method, policy, threshold))
        out["arms"][name] = {
            k: s[k]
            for k in (
                "queries",
                "clusters",
                "precision",
                "recall",
                "f1",
                "top1",
                "recall_at",
                "no_match_false_positive_rate",
                "mean_returned",
                "ci",
            )
        }
    return out


# ── Dense query ─────────────────────────────────────────────────────────────


def dense(directory: Path, *, rounds: int = 5) -> dict[str, Any]:
    frozen = json.loads((directory / "selection.json").read_text())
    manifest = corpus.load_manifest(ROOT)
    universe = corpus.build_universe(manifest, "all")
    config = load_config(ROOT)
    provisional = dict(config) | {
        "plate_measures": "weighted_levenshtein",
        "plate_weights": "1",
        "eligibility": "distance",
        "max_distance": 2.0,
    }
    report: dict[str, Any] = {
        "query": DENSE_QUERY,
        "corpus": {
            "snapshots": {s.source_id: s.rows_returned for s in universe.snapshots},
            "projected_plate_records": len(universe.records),
            "distinct_values": len(universe.values),
            "source": "in-memory snapshots built from the Part A + Part B generators",
        },
        "rounds": rounds,
        "measured": "rank_all only: projection, index build, verification, context, evidence; "
        "no HTTP, source reads, serialisation or rendering",
        "configs": {},
        "environment": environment(),
    }
    for name, cfg in (("frozen", config), ("provisional", provisional)):
        times = []
        result = None
        for _ in range(rounds):
            started = time.perf_counter()
            result = rank_all((QueryInput(text=DENSE_QUERY),), universe.snapshots, cfg)
            times.append((time.perf_counter() - started) * 1000)
        assert result is not None
        vehicles = [c for c in result.candidates if c.identity_kind == "vehicle"]
        report["configs"][name] = {
            "plate": {k: cfg[k] for k in ("plate_measures", "plate_weights", "eligibility")}
            | {
                "threshold": cfg["max_distance"]
                if cfg["eligibility"] == "distance"
                else cfg["min_similarity"]
            },
            "candidates": len(result.candidates),
            "vehicles": len(vehicles),
            "unresolved": len(result.candidates) - len(vehicles),
            "evidence_links": sum(s.total for s in result.record_sets),
            "record_pool": len(result.records),
            "top_vehicles": [
                {"plate": c.plate.raw, "distance": c.distance, "rank_score": round(c.rank_score, 6)}
                for c in vehicles[:5]
            ],
            "p50_ms": percentile(times, 0.5),
            "p95_ms": percentile(times, 0.95),
            "max_ms": max(times),
        }
    report["selection"] = {k: frozen[k] for k in ("method", "policy", "threshold")}
    write(directory / "dense.json", report)
    return report
