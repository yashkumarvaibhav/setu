"""Published hand-configured measure/combination interface, independent of retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from math import floor, inf, isfinite, nextafter

from record_match import measures
from record_match.bounded import bounded_edit_tenths
from record_match.measures import MeasureConfig, fit_tfidf

Config = dict[str, str | int | float]
# Every component except Ratcliff-Obershelp is symmetric (measures.md); Ratcliff's tie
# rule is directional, so a combination containing it is never symmetrised.
DIRECTIONAL = frozenset({"ratcliff_obershelp"})
# Cheapest first, so a hopeless pair is rejected before the edit-distance DP runs.
COST_ORDER = (
    "dice",
    "jaccard",
    "jaro",
    "jaro_winkler",
    "tfidf_cosine",
    "ratcliff_obershelp",
    "levenshtein",
    "weighted_levenshtein",
)
NAMES = (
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
class Score:
    similarity: float
    distance: float | None
    components: dict[str, float | int | None]


class Scorer:
    def __init__(self, config: Config, plates: tuple[str, ...], words: tuple[str, ...]):
        self.config = config
        if float(config.get("edit_cost", 1)) != 1:
            raise ValueError("the published measure library uses unit insertion/deletion cost")
        pairs = str(config.get("ocr_pairs", "O0,I1,S5,B8,Z2")).replace(" (bidirectional)", "")
        self.measure_config = MeasureConfig(
            ocr_substitution_cost=float(config.get("ocr_substitution_cost", 0.3)),
            ocr_pairs=tuple(pairs.split(",")),
        )
        self.plate_names, self.plate_weights = self.selection("plate")
        self.context_names, self.context_weights = self.selection("context")
        self.mode = str(config.get("eligibility", "distance"))
        if self.mode not in ("distance", "similarity"):
            raise ValueError("eligibility must be distance or similarity")
        if self.mode == "distance" and (
            len(self.plate_names) != 1 or self.plate_names[0] not in NAMES[:2]
        ):
            raise ValueError("distance eligibility needs one edit measure")
        self.limit = float(config["max_distance"])
        self.threshold = float(config.get("min_similarity", 0.8))
        if not isfinite(self.limit) or self.limit < 0 or not 0 <= self.threshold <= 1:
            raise ValueError("invalid plate threshold")
        self.plate_corpus = (
            fit_tfidf(plates, representation="qgrams", config=self.measure_config)
            if plates
            else None
        )
        self.word_corpus = (
            fit_tfidf(words, representation="words", config=self.measure_config) if words else None
        )
        self.cache: dict[tuple[str, str, bool], Score] = {}
        self.eligibility_cache: dict[tuple[str, str, bool], Score | None] = {}
        self.symmetric = not DIRECTIONAL & set(self.plate_names)
        self.pruned = 0
        self.gram_cache: dict[str, frozenset[str]] = {}

    def selection(self, kind: str) -> tuple[tuple[str, ...], tuple[float, ...]]:
        names = tuple(
            str(
                self.config.get(
                    kind + "_measures",
                    "weighted_levenshtein" if kind == "plate" else "levenshtein,jaro_winkler",
                )
            ).split(",")
        )
        weights = tuple(
            float(v)
            for v in str(
                self.config.get(kind + "_weights", "1" if kind == "plate" else "0.5,0.5")
            ).split(",")
        )
        if (
            len(names) != len(weights)
            or not names
            or any(n not in NAMES for n in names)
            or any(not isfinite(w) or w < 0 for w in weights)
            or abs(sum(weights) - 1) > 1e-9
        ):
            raise ValueError("invalid hand-set measure combination")
        return names, weights

    @property
    def proven_weighted(self) -> bool:
        return (
            self.mode == "distance"
            and self.plate_names == ("weighted_levenshtein",)
            and self.measure_config.ocr_substitution_cost == 0.3
        )

    def score(self, left: str, right: str, *, context: bool = False) -> Score:
        key = (left, right, context)
        if key in self.cache:
            return self.cache[key]
        names, weights = (
            (self.context_names, self.context_weights)
            if context
            else (self.plate_names, self.plate_weights)
        )
        components: dict[str, float | int | None] = {}
        distance = None
        for name in names:
            fn = getattr(measures, name)
            if name == "tfidf_cosine":
                result = fn(left, right, corpus=self.word_corpus if context else self.plate_corpus)
            else:
                result = fn(left, right, config=self.measure_config)
            components[name] = result.value
            if len(names) == 1 and name in NAMES[:2]:
                distance = result.distance
        similarity = sum(float(components[n] or 0) * w for n, w in zip(names, weights, strict=True))
        score = Score(similarity, distance, components)
        self.cache[key] = score
        return score

    def eligible(self, left: str, right: str, *, exhaustive: bool = False) -> Score | None:
        key = (
            (min(left, right), max(left, right), exhaustive)
            if self.proven_weighted or self.symmetric
            else (left, right, exhaustive)
        )
        if key not in self.eligibility_cache:
            self.eligibility_cache[key] = self._eligible(left, right, exhaustive=exhaustive)
        return self.eligibility_cache[key]

    def _eligible(self, left: str, right: str, *, exhaustive: bool = False) -> Score | None:
        if self.proven_weighted and not exhaustive:
            substitutions = {
                a: b
                for pair in self.measure_config.ocr_pairs
                for a, b in ((pair[0], pair[1]), (pair[1], pair[0]))
            }
            bounded = bounded_edit_tenths(
                left, right, floor(nextafter(self.limit * 10, inf)), substitutions
            )
            if bounded is None:
                return None
            distance = bounded / 10
            value = 1 - distance / max(len(left), len(right))
            return Score(value, distance, {"weighted_levenshtein": value})
        # Exact rejection for combinations; exhaustive=True keeps the unpruned oracle path.
        combination = self.mode == "similarity" and len(self.plate_names) > 1
        if combination and not exhaustive and self._hopeless(left, right):
            self.pruned += 1
            return None
        if self.symmetric and (right, left, False) in self.cache:
            self.cache[(left, right, False)] = self.cache[(right, left, False)]
        score = self.score(left, right)
        accepted = (
            (score.distance is not None and score.distance <= self.limit)
            if self.mode == "distance"
            else score.similarity >= self.threshold
        )
        return score if accepted else None

    def _hopeless(self, left: str, right: str) -> bool:
        """True only if the pair cannot reach the threshold whatever the unscored parts are.

        Unscored components are bounded above: edit similarity by 1 - |m-n|/max(m,n)
        (any alignment needs |m-n| unit insertions/deletions), every other one by 1.
        Cheap set measures run first; then, if one edit component remains, a banded
        integer DP decides exactly whether its distance exceeds the budget the bound
        still allows; slower measures run last. A small margin keeps float summation
        order from ever rejecting a boundary pair. Survivors are scored in full.
        """
        weights = dict(zip(self.plate_names, self.plate_weights, strict=True))
        longest = max(len(left), len(right))
        edit_bound = 1 - abs(len(left) - len(right)) / longest if longest else 1.0
        need = self.threshold - 1e-9
        bound = sum(w * (edit_bound if n in NAMES[:2] else 1.0) for n, w in weights.items())
        order = sorted(weights, key=COST_ORDER.index)
        cheap_first = [n for n in order if n in ("dice", "jaccard")]
        rest = [n for n in order if n not in cheap_first and n not in NAMES[:2]]
        for name in cheap_first:
            bound -= weights[name] * (1.0 - self._value(name, left, right))
            if bound < need:
                return True
        edits = [n for n in weights if n in NAMES[:2]]
        if len(edits) == 1 and longest:
            distance = self._bounded_distance(edits[0], left, right, bound, weights, edit_bound)
            if distance is None:
                return True
            bound -= weights[edits[0]] * (edit_bound - (1 - distance / longest))
            if bound < need:
                return True
        for name in rest:
            bound -= weights[name] * (1.0 - self._value(name, left, right))
            if bound < need:
                return True
        return False

    def _value(self, name: str, left: str, right: str) -> float:
        if name in ("dice", "jaccard"):
            # Filter only: the same set formula over request-cached padded q-gram sets.
            a, b = self._grams(left), self._grams(right)
            if not a and not b:
                return 1.0
            shared = len(a & b)
            return 2 * shared / (len(a) + len(b)) if name == "dice" else shared / len(a | b)
        fn = getattr(measures, name)
        result = (
            fn(left, right, corpus=self.plate_corpus)
            if name == "tfidf_cosine"
            else fn(left, right, config=self.measure_config)
        )
        return float(result.value or 0)

    def _grams(self, text: str) -> frozenset[str]:
        held = self.gram_cache.get(text)
        if held is None:
            held = self.gram_cache[text] = measures.q_grams(
                text, q=self.measure_config.q, padding=self.measure_config.padding
            )
        return held

    def _bounded_distance(
        self,
        name: str,
        left: str,
        right: str,
        bound: float,
        weights: dict[str, float],
        edit_bound: float,
    ) -> float | None:
        """Exact edit distance if within the budget the bound allows; None if above it.

        Returns the unbounded lower-bound-safe value 0.0 when no budget can be derived,
        which never causes a rejection.
        """
        longest = max(len(left), len(right))
        others = bound - weights[name] * edit_bound
        required = (self.threshold - 1e-9 - others) / weights[name]
        cost = self.measure_config.ocr_substitution_cost
        cheap = round(cost * 10)
        if required <= 0 or (name == "weighted_levenshtein" and cheap != cost * 10):
            return 0.0
        pairs = (
            {p[0]: p[1] for p in self.measure_config.ocr_pairs}
            | {p[1]: p[0] for p in self.measure_config.ocr_pairs}
            if name == "weighted_levenshtein"
            else {}
        )
        # One extra tenth of budget: a rejection never depends on float rounding.
        budget = floor((1 - required) * longest * 10) + 1
        if budget < 0:
            return None
        tenths = bounded_edit_tenths(
            left, right, budget, pairs, cheap=cheap if name == "weighted_levenshtein" else 10
        )
        # The DP's distance feeds only the bound, never a returned score; the one-tenth
        # slack above keeps it safe. A survivor is scored in full by the measure library.
        return None if tenths is None else max(0.0, (tenths - 1) / 10)
