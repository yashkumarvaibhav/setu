"""Pure standard-library Part B components; no retrieval, learned weights or decisions."""

from .compare import NumericComparisons, compare_numeric
from .config import DEFAULT_CONFIG, MeasureConfig, load_measure_config
from .phonetic import plate_soundex, soundex
from .results import (
    ComponentResult,
    CosineResult,
    EditResult,
    JaroResult,
    PhoneticRun,
    PlateSoundexResult,
    QGramResult,
    RatcliffResult,
    SoundexResult,
    SubstringBlock,
    TermWeight,
    WinklerResult,
)
from .sequence import jaro, jaro_winkler, levenshtein, weighted_levenshtein
from .substring import ratcliff_obershelp
from .tokens import (
    TfidfCorpus,
    dice,
    fit_tfidf,
    jaccard,
    overlap,
    q_grams,
    tfidf_cosine,
    word_tokens,
)

__all__ = [
    "DEFAULT_CONFIG",
    "ComponentResult",
    "CosineResult",
    "EditResult",
    "JaroResult",
    "MeasureConfig",
    "NumericComparisons",
    "PhoneticRun",
    "PlateSoundexResult",
    "QGramResult",
    "RatcliffResult",
    "SoundexResult",
    "SubstringBlock",
    "TermWeight",
    "TfidfCorpus",
    "WinklerResult",
    "compare_numeric",
    "dice",
    "fit_tfidf",
    "jaccard",
    "jaro",
    "jaro_winkler",
    "levenshtein",
    "load_measure_config",
    "overlap",
    "plate_soundex",
    "q_grams",
    "ratcliff_obershelp",
    "soundex",
    "tfidf_cosine",
    "weighted_levenshtein",
    "word_tokens",
]
