"""Predeclared methods, hand-set combinations and threshold grids (no learning, no optimiser).

Every value comes from the published measure library (record_match.measures) with the
same configuration and call shape as the live Scorer, or from Part A's own resolver.
Combinations use the live Scorer's formula, sum(value * weight) in declared order, so a
winning combination is executable by config/record-matcher.toml without new code.
"""

from __future__ import annotations

import hashlib
import json
from array import array
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from math import isnan
from typing import Any

from mediator.normalize import canon_vrn
from mediator.resolve import confusion_distance
from record_match import measures
from record_match.measures import MeasureConfig, fit_tfidf, plate_soundex, q_grams
from record_match.rank import comparison

SIMILARITY_GRID = tuple(round(0.50 + 0.05 * i, 2) for i in range(11))  # 0.50 … 1.00
WEIGHTED_GRID = tuple(round(0.1 * i, 1) for i in range(31))  # 0.0 … 3.0
UNIT_GRID = (0.0, 1.0, 2.0, 3.0)
COUNT_GRID = tuple(float(i) for i in range(1, 16))
LIVE = (
    "levenshtein",
    "weighted_levenshtein",
    "jaro",
    "jaro_winkler",
    "jaccard",
    "dice",
    "tfidf_cosine",
    "ratcliff_obershelp",
)


@dataclass(frozen=True)
class Policy:
    kind: str  # "distance" (<=), "similarity" (>=) or "count" (>=)
    grid: tuple[float, ...]
    published: float | None = None  # an operating point already in use, if any


@dataclass(frozen=True)
class Method:
    id: str
    label: str
    group: str  # "baseline" or "combination"
    components: tuple[tuple[str, float], ...]
    policies: tuple[Policy, ...]
    note: str

    @property
    def live(self) -> bool:
        return all(name in LIVE for name, _ in self.components)

    @property
    def single(self) -> bool:
        return len(self.components) == 1


def _single(id: str, label: str, component: str, note: str, *policies: Policy) -> Method:
    return Method(id, label, "baseline", ((component, 1.0),), policies, note)


SIM = Policy("similarity", SIMILARITY_GRID)
METHODS: tuple[Method, ...] = (
    _single(
        "exact_part_a",
        "Exact (Part A)",
        "exact_part_a",
        "Part A canonical equality: uppercase, strip non-alphanumerics, compare.",
        Policy("similarity", (1.0,), 1.0),
    ),
    _single(
        "weighted_part_a",
        "Weighted, blocked (Part A)",
        "weighted_part_a",
        "Part A resolver: block on length and leading state code, then OCR-weighted distance.",
        Policy("distance", WEIGHTED_GRID, 1.0),
    ),
    _single(
        "levenshtein",
        "Edit distance",
        "levenshtein",
        "Unit insert/delete/substitute; an adjacent swap costs two.",
        Policy("distance", UNIT_GRID),
        SIM,
    ),
    _single(
        "weighted_levenshtein",
        "OCR-weighted edit distance",
        "weighted_levenshtein",
        "As edit distance, but O/0, I/1, S/5, B/8, Z/2 substitutions cost 0.3.",
        Policy("distance", WEIGHTED_GRID, 2.0),
        SIM,
    ),
    _single(
        "jaro", "Jaro", "jaro", "Matching characters within a window, half-transpositions.", SIM
    ),
    _single(
        "jaro_winkler",
        "Jaro-Winkler",
        "jaro_winkler",
        "Jaro plus a bonus for a shared prefix of up to four characters.",
        SIM,
    ),
    _single(
        "overlap_q2",
        "Bigram overlap",
        "overlap_q2",
        "Count of shared padded bigrams (a count, ranked by count / query bigrams).",
        Policy("count", COUNT_GRID),
    ),
    _single(
        "jaccard_q2", "Jaccard q=2", "jaccard", "Padded bigram sets, |A and B| / |A or B|.", SIM
    ),
    _single(
        "jaccard_q3", "Jaccard q=3", "jaccard_q3", "Padded trigram sets, |A and B| / |A or B|.", SIM
    ),
    _single("dice_q2", "Dice q=2", "dice", "Padded bigram sets, 2|A and B| / (|A|+|B|).", SIM),
    _single("dice_q3", "Dice q=3", "dice_q3", "Padded trigram sets, 2|A and B| / (|A|+|B|).", SIM),
    _single(
        "tfidf_cosine",
        "TF-IDF cosine",
        "tfidf_cosine",
        "Bigram bags weighted by smoothed IDF over the snapshot's plate corpus.",
        SIM,
    ),
    _single(
        "ratcliff_obershelp",
        "Ratcliff-Obershelp",
        "ratcliff_obershelp",
        "Recursive longest common blocks, 2M/(m+n); query is the left side.",
        SIM,
    ),
    _single(
        "plate_soundex",
        "Plate Soundex",
        "plate_soundex",
        "Equal labelled codes: letter runs by Soundex, digit runs literal.",
        Policy("similarity", (1.0,), 1.0),
    ),
    Method(
        "combo_wlev_jw",
        "0.5 weighted edit + 0.5 Jaro-Winkler",
        "combination",
        (("weighted_levenshtein", 0.5), ("jaro_winkler", 0.5)),
        (SIM,),
        "Edit cost with a prefix-sensitive character match.",
    ),
    Method(
        "combo_wlev_jaccard",
        "0.5 weighted edit + 0.5 Jaccard",
        "combination",
        (("weighted_levenshtein", 0.5), ("jaccard", 0.5)),
        (SIM,),
        "Edit cost with order-free bigram agreement.",
    ),
    Method(
        "combo_wlev_ratcliff",
        "0.5 weighted edit + 0.5 Ratcliff",
        "combination",
        (("weighted_levenshtein", 0.5), ("ratcliff_obershelp", 0.5)),
        (SIM,),
        "Edit cost with contiguous block agreement.",
    ),
    Method(
        "combo_mix3",
        "0.4 weighted edit + 0.3 Jaro-Winkler + 0.3 Dice",
        "combination",
        (("weighted_levenshtein", 0.4), ("jaro_winkler", 0.3), ("dice", 0.3)),
        (SIM,),
        "Three families: edit, character window, bigram set.",
    ),
)
BY_ID = {m.id: m for m in METHODS}


def plan() -> dict[str, object]:
    return {
        "task": "SETU-0068",
        "methods": [asdict(m) for m in METHODS],
        "primary": "mean of forward vehicle-pair F1 and reverse record-pair F1 (validation)",
        "threshold_rule": "maximise primary; equal primary -> median grid point of the "
        "tied set (lower median); this is the plateau's middle, not a fitted value",
        "tie_margin": 0.01,
        "tie_break": [
            "forward top-1 vehicle accuracy (plate + context)",
            "lower no-match false-positive rate",
            "a proved lossless candidate index exists in the live runtime",
            "a single measure over a combination",
            "method id (deterministic)",
        ],
        "context_weights": "fixed SETU-0067 values from config/record-matcher.toml; not tuned",
    }


def plan_digest() -> str:
    text = json.dumps(plan(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Value:
    value: float | None  # None: not compared (blocked out, or missing)
    distance: float | None = None


NAN = float("nan")


class Table:
    """One measure over every (query, value) pair, as per-query float arrays (NaN = None)."""

    def __init__(self, values: Sequence[str], rows: Mapping[str, tuple[array, array]]):
        self.values = tuple(values)
        self.position = {v: i for i, v in enumerate(self.values)}
        self.rows = dict(rows)

    def __getitem__(self, pair: tuple[str, str]) -> Value:
        sims, dists = self.rows[pair[0]]
        i = self.position[pair[1]]
        return Value(_none(sims[i]), _none(dists[i]))


def _none(x: float) -> float | None:
    return None if isnan(x) else x


def _part_a_block(query: str, value: str) -> bool:
    q, v = canon_vrn(query), canon_vrn(value)
    return len(q) >= 2 and q[0].isalpha() and q[1].isalpha() and len(q) == len(v) and q[:2] == v[:2]


def _component(
    name: str, queries: Sequence[str], values: Sequence[str], documents: Sequence[str]
) -> dict[str, tuple[array, array]]:
    config = MeasureConfig()
    corpus = (
        fit_tfidf(documents, representation="qgrams", config=config)
        if name == "tfidf_cosine"
        else None
    )
    codes = (
        {s: plate_soundex(s, config=config).code for s in {*queries, *values}}
        if name == "plate_soundex"
        else {}
    )
    rows: dict[str, tuple[array, array]] = {}
    for q in queries:
        sims, dists = array("d"), array("d")
        for v in values:
            value: float | None
            distance: float | None = None
            if name == "exact_part_a":
                value = 1.0 if canon_vrn(q) == canon_vrn(v) else 0.0
            elif name == "weighted_part_a":
                if _part_a_block(q, v):
                    distance = confusion_distance(q, v)
                    value = 1 - distance / max(len(q), len(v))
                else:
                    value = None
            elif name == "plate_soundex":
                value = 1.0 if codes[q] == codes[v] else 0.0
            elif name == "overlap_q2":
                value = float(measures.overlap(q, v, config=config).value)
            elif name in ("jaccard_q3", "dice_q3"):
                fn = measures.jaccard if name == "jaccard_q3" else measures.dice
                value = fn(q, v, q=3, config=config).value
            elif name == "tfidf_cosine":
                assert corpus is not None
                value = measures.tfidf_cosine(q, v, corpus=corpus).value
            else:
                result = getattr(measures, name)(q, v, config=config)
                value, distance = result.value, getattr(result, "distance", None)
            sims.append(NAN if value is None else float(value))
            dists.append(NAN if distance is None else float(distance))
        rows[q] = (sims, dists)
    return rows


def components(
    names: Iterable[str],
    queries: Sequence[str],
    values: Sequence[str],
    documents: Sequence[str],
    *,
    workers: int = 1,
) -> dict[str, Table]:
    """Every (query, value) pair, exhaustively. documents: the snapshot plate corpus."""
    names = list(dict.fromkeys(names))
    if workers > 1 and len(names) > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {n: pool.submit(_component, n, queries, values, documents) for n in names}
            return {n: Table(values, f.result()) for n, f in futures.items()}
    return {n: Table(values, _component(n, queries, values, documents)) for n in names}


@dataclass(frozen=True)
class Scores:
    """Per query comparison: ranking similarity and distance/count arrays over values."""

    method: Method
    values: tuple[str, ...]
    rows: Mapping[str, tuple[array, array]]


def combine(method: Method, tables: Mapping[str, Table]) -> Scores:
    first = tables[method.components[0][0]]
    rows: dict[str, tuple[array, array]] = {}
    for q, (sims, dists) in first.rows.items():
        if method.single:
            if method.id == "overlap_q2":
                grams = len(q_grams(q)) or 1
                rows[q] = (array("d", (min(1.0, c / grams) for c in sims)), sims)
            else:
                rows[q] = (sims, dists)
        else:
            # Exactly the live Scorer's arithmetic: sum(float(v or 0) * w), declared order.
            parts = [(tables[n].rows[q][0], w) for n, w in method.components]
            combined = array(
                "d",
                (
                    sum(float(0 if isnan(p[i]) else p[i]) * w for p, w in parts)
                    for i in range(len(sims))
                ),
            )
            rows[q] = (combined, array("d", [NAN]) * len(sims))
    return Scores(method, first.values, rows)


def score_method(method: Method, universe: Any, queries: Iterable[Any]) -> Scores:
    return score_all([method], universe, queries)[method.id]


def score_all(
    chosen: Sequence[Method], universe: Any, queries: Iterable[Any], *, workers: int = 1
) -> dict[str, Scores]:
    texts = sorted({comparison(t) for q in queries for t in q.texts})
    names = [n for m in chosen for n, _ in m.components]
    tables = components(names, texts, universe.values, universe.plate_documents, workers=workers)
    return {m.id: combine(m, tables) for m in chosen}


def from_config(config: Mapping[str, object]) -> tuple[Method, Policy, float]:
    """The benchmark method, policy and threshold that a record-matcher config executes."""
    names = tuple(str(config["plate_measures"]).split(","))
    weights = tuple(float(w) for w in str(config["plate_weights"]).split(","))
    for method in METHODS:
        if (
            method.live
            and tuple(n for n, _ in method.components) == names
            and tuple(w for _, w in method.components) == weights
        ):
            kind = str(config["eligibility"])
            policy = next(p for p in method.policies if p.kind == kind)
            threshold = float(
                config["max_distance"] if kind == "distance" else config["min_similarity"]
            )
            return method, policy, threshold
    raise ValueError(f"config does not name a predeclared method: {names} {weights}")


def to_config(method: Method, policy: Policy, threshold: float) -> dict[str, str | float]:
    if not method.live:
        raise ValueError(f"{method.id} is not executable by the live scorer")
    out: dict[str, str | float] = {
        "plate_measures": ",".join(n for n, _ in method.components),
        "plate_weights": ",".join(_weight(w) for _, w in method.components),
        "eligibility": policy.kind,
    }
    out["max_distance" if policy.kind == "distance" else "min_similarity"] = threshold
    return out


def _weight(w: float) -> str:
    return "1" if w == 1 else repr(w)
