"""C§16 filter-then-verify primitives. Pure stdlib, request-owned, no I/O or cache.

Set bounds use deduplicated tokens. Edit bounds use UNPADDED q-gram bags, never
set cardinalities. See docs/part-b/blocking.md for proofs and float conventions.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from math import ceil, floor, inf, isfinite, nextafter
from typing import Literal

BLOCKING_VERSION = "course-blocking-1"
type SetMeasure = Literal["overlap", "jaccard", "dice"]


@dataclass(frozen=True)
class Stage:
    name: str
    candidates: int
    elapsed_ms: float


@dataclass(frozen=True)
class CandidateTrace:
    universe: int
    candidates: int
    reduction: float
    stages: tuple[Stage, ...]
    fallback_reason: str | None = None
    fallback_candidates: int = 0
    verified: int = 0
    verification_ms: float = 0
    config_version: str = BLOCKING_VERSION


@dataclass(frozen=True)
class CandidateSet:
    ids: frozenset[int]
    trace: CandidateTrace


def _result(
    ids: Iterable[int],
    universe: int,
    stages: list[Stage],
    *,
    reason: str | None = None,
    fallback: int = 0,
) -> CandidateSet:
    held = frozenset(ids)
    return CandidateSet(
        held,
        CandidateTrace(
            universe,
            len(held),
            1 - len(held) / universe if universe else 0,
            tuple(stages),
            reason,
            fallback,
        ),
    )


def _stage(name: str, ids: Iterable[int], started: float) -> Stage:
    return Stage(
        name,
        len(ids) if isinstance(ids, (set, frozenset)) else len(tuple(ids)),
        (time.perf_counter() - started) * 1000,
    )


@dataclass(frozen=True)
class SetRule:
    measure: SetMeasure
    threshold: float
    strict: bool = False

    def __post_init__(self) -> None:
        if self.measure not in ("overlap", "jaccard", "dice"):
            raise ValueError("no proved set bound for this measure")
        if not isfinite(self.threshold) or self.threshold < 0:
            raise ValueError("threshold must be finite and nonnegative")
        if self.measure != "overlap" and self.threshold > 1:
            raise ValueError("normalized similarity threshold must be at most one")

    @property
    def conservative(self) -> Fraction:
        # A rational score rounded to float may meet t just below its exact value.
        # The previous representable float is a safe lower bound for that rational.
        return Fraction.from_float(max(0, nextafter(float(self.threshold), -inf)))

    def minimum(self, size: int) -> int:
        if self.measure == "overlap":
            return floor(self.threshold) + 1 if self.strict else ceil(self.threshold)
        t = self.conservative
        return ceil(t * size) if self.measure == "jaccard" else ceil(t * size / (2 - t))

    def required(self, a: int, b: int) -> int:
        if self.measure == "overlap":
            return self.minimum(a)
        t = self.conservative
        return ceil(t * (a + b) / (1 + t if self.measure == "jaccard" else 2))

    def accepts(self, score: float) -> bool:
        return score > self.threshold if self.strict else score >= self.threshold


def position_possible(
    left: Iterable[str],
    right: Iterable[str],
    required: int,
    order: Sequence[str],
) -> bool:
    """Merge by ONE total order; matched + min(unseen lengths) is an upper bound.

    A false return skips the expensive verifier. True is only a candidate, never a
    declared match. Advancing past mismatches cannot hide a later match in this order.
    """
    ranks = {token: i for i, token in enumerate(order)}

    def key(token: str) -> tuple[int, str]:
        return ranks.get(token, -1), token  # same OOV order on both sides

    a, b = sorted(set(left), key=key), sorted(set(right), key=key)
    i = j = matched = 0
    while True:
        if matched + min(len(a) - i, len(b) - j) < required:
            return False
        if matched >= required:
            return True
        if i == len(a) or j == len(b):
            return False
        if a[i] == b[j]:
            matched += 1
            i += 1
            j += 1
        elif key(a[i]) < key(b[j]):
            i += 1
        else:
            j += 1


class TokenIndex:
    """Set postings, size buckets and globally ordered prefixes for a single request."""

    def __init__(
        self,
        documents: Sequence[Iterable[str]],
        *,
        order_documents: Sequence[Iterable[str]] | None = None,
    ) -> None:
        started = time.perf_counter()
        self.documents = tuple(frozenset(d) for d in documents)
        frequencies: Counter[str] = Counter()
        for doc in self.documents if order_documents is None else order_documents:
            frequencies.update(set(doc))
        # Include all indexed terms even if an external order corpus omitted one.
        for doc in self.documents:
            for token in doc:
                frequencies.setdefault(token, 0)
        self.frequencies = dict(frequencies)
        self.order = tuple(sorted(frequencies, key=lambda t: (frequencies[t], t)))
        self._ranks = {t: i for i, t in enumerate(self.order)}
        self._ordered = tuple(self.ordered(d) for d in self.documents)
        self.postings: dict[str, set[int]] = defaultdict(set)
        self.sizes: dict[int, set[int]] = defaultdict(set)
        for i, doc in enumerate(self.documents):
            self.sizes[len(doc)].add(i)
            for token in doc:
                self.postings[token].add(i)
        self.index_ms = (time.perf_counter() - started) * 1000

    def ordered(self, tokens: Iterable[str]) -> tuple[str, ...]:
        return tuple(sorted(set(tokens), key=lambda t: (self._ranks.get(t, -1), t)))

    def inverted(self, tokens: Iterable[str]) -> frozenset[int]:
        return frozenset(i for t in tokens for i in self.postings.get(t, ()))

    def size_candidates(self, query: Iterable[str], threshold: float) -> frozenset[int]:
        rule = SetRule("jaccard", threshold)
        size, t = len(set(query)), rule.conservative
        if not t:
            return frozenset(range(len(self.documents)))
        return frozenset(
            i
            for n, bucket in self.sizes.items()
            if ceil(t * size) <= n <= floor(size / t)
            for i in bucket
        )

    def prefix_candidates(
        self,
        query: Iterable[str],
        minimum_overlap: int,
        *,
        indexed: bool = False,
    ) -> frozenset[int]:
        return self._prefix(query, SetRule("overlap", minimum_overlap), indexed=indexed)

    def _prefix(self, query: Iterable[str], rule: SetRule, *, indexed: bool) -> frozenset[int]:
        a = self.ordered(query)
        k = rule.minimum(len(a))
        if k <= 0:
            return frozenset(range(len(self.documents)))
        if k > len(a):
            return frozenset()
        prefix = a[: len(a) - k + 1]
        if not indexed:
            # Empty/empty normalized measures have similarity one.
            return self.inverted(prefix)
        postings: dict[str, set[int]] = defaultdict(set)
        for i, b in enumerate(self._ordered):
            needed = rule.minimum(len(b))
            if 0 < needed <= len(b):
                for token in b[: len(b) - needed + 1]:
                    postings[token].add(i)
        return frozenset(i for token in prefix for i in postings.get(token, ()))

    def candidates(self, query: Iterable[str], rule: SetRule) -> CandidateSet:
        a = frozenset(query)
        stages: list[Stage] = []
        started = time.perf_counter()
        ids = frozenset(
            i
            for n, bucket in self.sizes.items()
            if rule.required(len(a), n) <= min(len(a), n)
            for i in bucket
        )
        # Empty/empty Jaccard and Dice are special score=1, raw overlap is zero.
        empty = (
            frozenset(self.sizes.get(0, ())) if not a and rule.measure != "overlap" else frozenset()
        )
        ids |= empty
        stages.append(_stage("size", ids, started))
        zero = (
            frozenset(i for i in ids if rule.required(len(a), len(self.documents[i])) <= 0) | empty
        )
        started = time.perf_counter()
        ids &= self.inverted(a) | zero
        stages.append(_stage("inverted", ids, started))
        started = time.perf_counter()
        ids &= self._prefix(a, rule, indexed=False) | zero
        stages.append(_stage("prefix", ids, started))
        started = time.perf_counter()
        ids &= self._prefix(a, rule, indexed=True) | zero
        stages.append(_stage("prefix_inverted", ids, started))
        started = time.perf_counter()
        ids = frozenset(
            i
            for i in ids
            if i in empty
            or position_possible(
                a,
                self.documents[i],
                rule.required(len(a), len(self.documents[i])),
                self.order,
            )
        )
        stages.append(_stage("position", ids, started))
        return _result(
            ids,
            len(self.documents),
            stages,
            reason="zero overlap bound: include zero-shared-token bucket" if zero else None,
            fallback=len(zero),
        )

    def search(
        self,
        query: Iterable[str],
        rule: SetRule,
        *,
        scorer: Callable[[frozenset[str], frozenset[str]], float] | None = None,
    ) -> CandidateSet:
        a = frozenset(query)
        candidates = self.candidates(a, rule)
        started = time.perf_counter()

        def score(b: frozenset[str]) -> float:
            common = len(a & b)
            if rule.measure == "overlap":
                return float(common)
            if rule.measure == "jaccard":
                return common / len(a | b) if a or b else 1.0
            return 2 * common / (len(a) + len(b)) if a or b else 1.0

        result = frozenset(
            i
            for i in candidates.ids
            if rule.accepts(scorer(a, self.documents[i]) if scorer else score(self.documents[i]))
        )
        return CandidateSet(
            result,
            replace(
                candidates.trace,
                verified=len(candidates.ids),
                verification_ms=(time.perf_counter() - started) * 1000,
            ),
        )


def unpadded_grams(text: str, q: int) -> Counter[str]:
    return Counter(text[i : i + q] for i in range(max(0, len(text) - q + 1)))


class EditIndex:
    """Unpadded q-gram MULTISET postings + length buckets (C§16.2).

    With fold_pairs, the caller promises EXACTLY those substitutions cost <=1 and
    all other edits cost 1. Folding disjoint pairs makes cheap substitutions free;
    unit edit distance of folded strings is a lower bound on weighted distance.
    Without folding, minimum_cost bounds the number of ordinary edits conservatively.
    """

    def __init__(
        self,
        values: Sequence[str],
        *,
        q: int = 2,
        fold_pairs: tuple[str, ...] = (),
    ) -> None:
        if type(q) is not int or q < 1:
            raise ValueError("q must be a positive integer")
        chars = "".join(fold_pairs)
        if any(len(p) != 2 for p in fold_pairs) or len(set(chars)) != len(chars):
            raise ValueError("fold pairs must be disjoint pairs of distinct characters")
        started = time.perf_counter()
        self.values = tuple(values)
        self.q = q
        self._fold = {c: min(p) for p in fold_pairs for c in p}
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.lengths: dict[int, set[int]] = defaultdict(set)
        self.grams = tuple(unpadded_grams(self.fold(s), q) for s in values)
        self.counts = tuple(sum(g.values()) for g in self.grams)
        for i, (value, grams) in enumerate(zip(values, self.grams, strict=True)):
            self.lengths[len(value)].add(i)
            for token, count in grams.items():
                self.postings[token].append((i, count))
        self.index_ms = (time.perf_counter() - started) * 1000

    def fold(self, text: str) -> str:
        return "".join(self._fold.get(c, c) for c in text) if self._fold else text

    def candidates(self, query: str, budget: float, *, minimum_cost: float = 1) -> CandidateSet:
        if (
            not isfinite(budget)
            or budget < 0
            or not isfinite(minimum_cost)
            or not 0 <= minimum_cost <= 1
        ):
            raise ValueError("finite budget >=0 and minimum edit cost in [0,1] required")
        universe = len(self.values)
        if minimum_cost == 0:
            return _result(
                range(universe),
                universe,
                [],
                reason="zero minimum edit cost: exhaustive verification",
                fallback=universe,
            )
        started = time.perf_counter()
        # Generic floating-cost DP can round down. One extra ordinary edit is safe.
        k = (
            floor(nextafter(budget, inf))
            if minimum_cost == 1
            else ceil(nextafter(budget / minimum_cost, inf))
        )
        ids = frozenset(
            i for n, bucket in self.lengths.items() if abs(len(query) - n) <= k for i in bucket
        )
        stages = [_stage("edit_size", ids, started)]
        grams = unpadded_grams(self.fold(query), self.q)
        count = sum(grams.values())
        lower = {i: max(count, self.counts[i]) - self.q * k for i in ids}
        zero = frozenset(i for i in ids if lower[i] <= 0)
        started = time.perf_counter()
        overlaps: Counter[int] = Counter()
        for token, copies in grams.items():
            for i, n in self.postings.get(token, ()):
                if i in ids:
                    overlaps[i] += min(copies, n)
        candidates = zero | frozenset(i for i, n in overlaps.items() if n >= lower[i])
        stages.append(
            _stage("folded_qgram_bag" if self._fold else "qgram_bag", candidates, started)
        )
        return _result(
            candidates,
            universe,
            stages,
            reason="nonpositive q-gram bound: exhaustive length bucket" if zero else None,
            fallback=len(zero),
        )


def union_candidates(channels: Sequence[CandidateSet | None], universe: int) -> CandidateSet:
    """Union lossless retrieval channels; None means an unproved channel/ensemble.

    For OR eligibility every arm needs a safe superset. An arbitrary weighted
    ensemble has no implied per-arm cutoff: pass None until its bound is proved.
    No channels also means no proof. Never infer a bound from a scorer's name.
    """
    for channel in channels:
        if channel is not None and (
            channel.trace.universe != universe or any(i < 0 or i >= universe for i in channel.ids)
        ):
            raise ValueError("channel belongs to a different candidate universe")
    started = time.perf_counter()
    if not channels or any(c is None for c in channels):
        ids = frozenset(range(universe))
        return _result(
            ids,
            universe,
            [_stage("exhaustive_union", ids, started)],
            reason="unproved scorer or ensemble: exhaustive verification",
            fallback=universe,
        )
    ids = frozenset(i for channel in channels if channel is not None for i in channel.ids)
    reasons = sorted(
        {c.trace.fallback_reason for c in channels if c is not None and c.trace.fallback_reason}
    )
    return _result(
        ids,
        universe,
        [_stage("channel_union", ids, started)],
        reason="; ".join(reasons) if reasons else None,
        fallback=sum(c.trace.fallback_candidates for c in channels if c is not None),
    )


def verify_candidates(
    candidates: CandidateSet,
    scorer: Callable[[int], float | None],
    accepts: Callable[[float], bool],
) -> CandidateSet:
    """Exact scoring of a union, including unproved exhaustive fallback and its cost.

    None is missing evidence, never agreement. The caller supplies the actual
    score/ensemble and comparison, not an invented bound for it.
    """
    started = time.perf_counter()
    matches = set()
    for i in sorted(candidates.ids):
        score = scorer(i)
        if score is not None and accepts(score):
            matches.add(i)
    return CandidateSet(
        frozenset(matches),
        replace(
            candidates.trace,
            verified=len(candidates.ids),
            verification_ms=(time.perf_counter() - started) * 1000,
        ),
    )
