"""Pure standard-library Part B components; no retrieval, learned weights or decisions."""

from .config import DEFAULT_CONFIG, MeasureConfig
from .results import ComponentResult, EditResult, JaroResult, WinklerResult
from .sequence import jaro, jaro_winkler, levenshtein, weighted_levenshtein

__all__ = [
    "DEFAULT_CONFIG",
    "ComponentResult",
    "EditResult",
    "JaroResult",
    "MeasureConfig",
    "WinklerResult",
    "jaro",
    "jaro_winkler",
    "levenshtein",
    "weighted_levenshtein",
]
