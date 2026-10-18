"""C§15.1-2: padded character sets and fitted, immutable corpus-based TF-IDF."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from math import fsum, log, sqrt
from typing import Literal

from .config import DEFAULT_CONFIG, IdfMode, MeasureConfig, Representation
from .results import CosineResult, QGramResult, TermWeight, missing_sides


def _validate_q(q: int, padding: str) -> None:
    if type(q) is not int or q < 1:
        raise ValueError("q must be a positive integer")
    if len(padding) != 1:
        raise ValueError("padding must be one reserved character")


def _gram_tokens(text: str, q: int, padding: str) -> tuple[str, ...]:
    _validate_q(q, padding)
    if padding in text:
        raise ValueError("input contains the reserved padding character")
    if not text:
        return ()
    padded = padding * (q - 1) + text + padding * (q - 1)
    return tuple(padded[i : i + q] for i in range(len(padded) - q + 1))


def q_grams(text: str, *, q: int = 2, padding: str = "#") -> frozenset[str]:
    """Set representation; TF-IDF uses the corresponding bag without deduplication."""
    return frozenset(_gram_tokens(text, q, padding))


def word_tokens(text: str) -> tuple[str, ...]:
    """Unicode casefold then whitespace split; punctuation retained, no stemming/stoplist."""
    return tuple(text.casefold().split())


def _set_measure(
    left: str | None,
    right: str | None,
    method: Literal["overlap", "jaccard", "dice"],
    q: int | None,
    padding: str | None,
    config: MeasureConfig,
) -> QGramResult:
    if q is not None or padding is not None:
        config = replace(
            config,
            q=q if q is not None else config.q,
            padding=padding if padding is not None else config.padding,
        )
    q, padding = config.q, config.padding
    _validate_q(q, padding)
    missing = missing_sides(left, right)
    a = q_grams(left, q=q, padding=padding) if left is not None else None
    b = q_grams(right, q=q, padding=padding) if right is not None else None
    common, union = (a & b, a | b) if a is not None and b is not None else (None, None)
    value: int | float | None = None
    if a is not None and b is not None and common is not None and union is not None:
        value = (
            len(common)
            if method == "overlap"
            else len(common) / len(union)
            if method == "jaccard" and union
            else 2 * len(common) / (len(a) + len(b))
            if method == "dice" and (a or b)
            else 1.0
        )
    return QGramResult(
        measure=method,
        value=value,
        missing=missing,
        config_version=config.version,
        config_digest=config.digest,
        q=q,
        padding=padding,
        left_tokens=tuple(sorted(a)) if a is not None else None,
        right_tokens=tuple(sorted(b)) if b is not None else None,
        intersection=tuple(sorted(common)) if common is not None else None,
        union=tuple(sorted(union)) if union is not None else None,
        explanation=(
            "Missing input: no comparison."
            if missing
            else f"Padded q={q} sets, marker={padding!r}, q-1 at each boundary; "
            f"intersection count={len(common or ())}, union count={len(union or ())}; "
            + {
                "overlap": "raw count |A&B| (unbounded)",
                "jaccard": "intersection_count/union_count, both empty=1",
                "dice": "2*|A&B|/(|A|+|B|), both empty=1",
            }[method]
        ),
    )


def overlap(
    left: str | None,
    right: str | None,
    *,
    q: int | None = None,
    padding: str | None = None,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> QGramResult:
    return _set_measure(left, right, "overlap", q, padding, config)


def jaccard(
    left: str | None,
    right: str | None,
    *,
    q: int | None = None,
    padding: str | None = None,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> QGramResult:
    return _set_measure(left, right, "jaccard", q, padding, config)


def dice(
    left: str | None,
    right: str | None,
    *,
    q: int | None = None,
    padding: str | None = None,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> QGramResult:
    return _set_measure(left, right, "dice", q, padding, config)


@dataclass(frozen=True)
class TfidfCorpus:
    document_count: int
    document_frequencies: tuple[tuple[str, int], ...]
    idf_mode: IdfMode
    representation: Representation
    q: int
    padding: str
    digest: str
    config_version: str
    config_digest: str

    def tokens(self, text: str) -> tuple[str, ...]:
        return (
            word_tokens(text)
            if self.representation == "words"
            else _gram_tokens(text, self.q, self.padding)
        )


def fit_tfidf(
    documents: Iterable[str],
    *,
    idf_mode: IdfMode | None = None,
    representation: Representation | None = None,
    q: int | None = None,
    padding: str | None = None,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> TfidfCorpus:
    """Fit ONLY explicitly supplied documents, never comparison queries or labels."""
    if any(option is not None for option in (idf_mode, representation, q, padding)):
        config = replace(
            config,
            idf_mode=idf_mode if idf_mode is not None else config.idf_mode,
            representation=representation if representation is not None else config.representation,
            q=q if q is not None else config.q,
            padding=padding if padding is not None else config.padding,
        )
    idf_mode, representation, q, padding = (
        config.idf_mode,
        config.representation,
        config.q,
        config.padding,
    )
    _validate_q(q, padding)
    bags = [
        tuple(sorted(word_tokens(d) if representation == "words" else _gram_tokens(d, q, padding)))
        for d in documents
    ]
    if not bags:
        raise ValueError("TF-IDF needs a nonempty explicit corpus")
    frequencies: Counter[str] = Counter()
    for bag in bags:
        frequencies.update(set(bag))
    payload = {
        "documents": sorted(bags),
        "idf_mode": idf_mode,
        "representation": representation,
        "q": q,
        "padding": padding,
        "config_version": config.version,
        "config_digest": config.digest,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return TfidfCorpus(
        len(bags),
        tuple(sorted(frequencies.items())),
        idf_mode,
        representation,
        q,
        padding,
        digest,
        config.version,
        config.digest,
    )


def _vector(text: str, corpus: TfidfCorpus) -> tuple[TermWeight, ...]:
    dfs = dict(corpus.document_frequencies)
    vector = []
    for term, tf in sorted(Counter(corpus.tokens(text)).items()):
        df = dfs.get(term, 0)
        idf = (
            0.0
            if not df
            # frozen vocabulary: unseen terms contribute zero in ALL modes
            else 1 + log((corpus.document_count + 1) / (df + 1))
            if corpus.idf_mode == "smoothed_log"
            else log(corpus.document_count / df)
            if corpus.idf_mode == "log"
            else corpus.document_count / df
        )
        vector.append(TermWeight(term, tf, df, idf, tf * idf))
    return tuple(vector)


def tfidf_cosine(
    left: str | None,
    right: str | None,
    *,
    corpus: TfidfCorpus,
) -> CosineResult:
    missing = missing_sides(left, right)
    a = _vector(left, corpus) if left is not None else None
    b = _vector(right, corpus) if right is not None else None
    norm_a = sqrt(fsum(t.weight**2 for t in a)) if a is not None else None
    norm_b = sqrt(fsum(t.weight**2 for t in b)) if b is not None else None
    dot: float | None = None
    value: float | None = None
    zero_norm = False
    if a is not None and b is not None:
        bv = {t.term: t.weight for t in b}
        dot = fsum(t.weight * bv.get(t.term, 0) for t in a)
        zero_norm = not norm_a or not norm_b
        if norm_a and norm_b:
            value = min(1.0, max(0.0, dot / (norm_a * norm_b)))
        else:
            value = float(left == right == "")
    return CosineResult(
        measure="tfidf_cosine",
        value=value,
        missing=missing,
        config_version=corpus.config_version,
        config_digest=corpus.config_digest,
        corpus_digest=corpus.digest,
        idf_mode=corpus.idf_mode,
        representation=corpus.representation,
        left_vector=a,
        right_vector=b,
        unseen_left=tuple(t.term for t in a if not t.df) if a is not None else None,
        unseen_right=tuple(t.term for t in b if not t.df) if b is not None else None,
        dot_product=dot,
        left_norm=norm_a,
        right_norm=norm_b,
        zero_norm=zero_norm,
        explanation=(
            "Missing input: no comparison."
            if missing
            else f"Raw-count TF, {corpus.idf_mode} IDF from N={corpus.document_count} "
            f"frozen {corpus.representation} documents; cosine dot={dot}, "
            f"norms=({norm_a},{norm_b}); unseen terms ignored; zero norm=0, "
            "literal empty/empty=1; no query-time refit."
        ),
    )
