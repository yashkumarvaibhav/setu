"""A benchmark hook returning nine independent components, with no winner or weights."""

from dataclasses import dataclass

from .config import DEFAULT_CONFIG, MeasureConfig
from .results import (
    CosineResult,
    EditResult,
    JaroResult,
    QGramResult,
    RatcliffResult,
    WinklerResult,
)
from .sequence import jaro, jaro_winkler, levenshtein, weighted_levenshtein
from .substring import ratcliff_obershelp
from .tokens import TfidfCorpus, dice, jaccard, overlap, tfidf_cosine


@dataclass(frozen=True)
class NumericComparisons:
    levenshtein: EditResult
    weighted_levenshtein: EditResult
    jaro: JaroResult
    jaro_winkler: WinklerResult
    overlap: QGramResult
    jaccard: QGramResult
    dice: QGramResult
    tfidf_cosine: CosineResult
    ratcliff_obershelp: RatcliffResult


def compare_numeric(
    left: str | None,
    right: str | None,
    *,
    corpus: TfidfCorpus,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> NumericComparisons:
    """The cosine component carries its own frozen corpus/config provenance."""
    return NumericComparisons(
        levenshtein(left, right, config=config),
        weighted_levenshtein(left, right, config=config),
        jaro(left, right, config=config),
        jaro_winkler(left, right, config=config),
        overlap(left, right, config=config),
        jaccard(left, right, config=config),
        dice(left, right, config=config),
        tfidf_cosine(left, right, corpus=corpus),
        ratcliff_obershelp(left, right, config=config),
    )
