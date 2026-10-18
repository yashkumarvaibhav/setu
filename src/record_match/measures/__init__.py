"""Pure standard-library Part B components; no retrieval, learned weights or decisions."""

from .config import DEFAULT_CONFIG, MeasureConfig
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
    "PhoneticRun",
    "PlateSoundexResult",
    "QGramResult",
    "RatcliffResult",
    "SoundexResult",
    "SubstringBlock",
    "TermWeight",
    "TfidfCorpus",
    "WinklerResult",
    "dice",
    "fit_tfidf",
    "jaccard",
    "jaro",
    "jaro_winkler",
    "levenshtein",
    "overlap",
    "plate_soundex",
    "q_grams",
    "ratcliff_obershelp",
    "soundex",
    "tfidf_cosine",
    "weighted_levenshtein",
    "word_tokens",
]
