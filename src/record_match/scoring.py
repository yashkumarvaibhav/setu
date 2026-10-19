"""Published hand-configured measure/combination interface, independent of retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from math import floor, inf, isfinite, nextafter

from record_match import measures
from record_match.bounded import bounded_edit_tenths
from record_match.measures import MeasureConfig, fit_tfidf

Config = dict[str, str | int | float]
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
            if self.proven_weighted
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
        score = self.score(left, right)
        accepted = (
            (score.distance is not None and score.distance <= self.limit)
            if self.mode == "distance"
            else score.similarity >= self.threshold
        )
        return score if accepted else None
