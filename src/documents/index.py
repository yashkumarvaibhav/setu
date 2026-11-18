"""A positional inverted index over the document repository.

Free text names a vehicle in any spelling its writer liked, so the index does two things a
plain word index does not.

* **Plates and identifiers are recognised, not tokenised.** ``ZZ 0A AA 0005``,
  ``ZZ-0A-AA-0005`` and ``zz0aaa0005`` all become the one marker ``plate:zz0aaa0005``; an
  FIR number ``FIR/ZZ/2026/000001`` becomes ``id:firzz2026000001``. A query asks for a marker,
  so spelling never decides whether a document is found — the same normalisation `§11.1`
  applies to structured plates, applied to text. Nothing is repaired: an OCR-damaged plate is
  a different marker.
* **Words keep their positions**, so a person or organisation named in a context ("Qorin
  Assurance", "Cohort Road PS") is matched as the *phrase* it is and not as three unrelated
  words that happen to appear somewhere in a document.

It is a few hundred documents, rebuilt in milliseconds and held in memory; nothing here is
approximate.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from documents.model import Document

# State-style plates (two letters, one or two digits, one to three letters, four digits)
# and Bharat-series plates, with any mix of spaces and hyphens between the groups.
PLATE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"[A-Za-z]{2}[\s-]?\d{1,2}[\s-]?[A-Za-z]{1,3}[\s-]?(?:[A-Za-z]{1,2}[\s-]?)?\d{4}"
    r"|\d{2}[\s-]?BH[\s-]?\d{4}[\s-]?[A-Za-z]{1,2}"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# Identifiers: separator-joined codes (FIR/ZZ/2026/000001, CHL-ZZ-2026-000002) and
# letters-then-long-digits codes (policy numbers such as QORIN20260000556). A code must
# contain a digit: "Uninsured-vehicle" and "Sub-Inspector" are words, not identifiers.
ID_RE = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9/-]*\d)(?:"
    r"[A-Za-z][A-Za-z0-9]*(?:[/-][A-Za-z0-9]+){1,}"
    r"|[A-Za-z]{2,8}\d{5,}"
    r")(?![A-Za-z0-9])"
)
WORD_RE = re.compile(r"[a-z0-9]+")

STOP_WORDS: frozenset[str] = frozenset(
    (  # noqa: SIM905
        "a an and are as at be by for from has have in is it its of on or that the this to was "
        "were will with which who whom into than then their there these those been being under "
        "over also not no but if so such may must can could would should shall"
    ).split()
)


def stem(word: str) -> str:
    """A deliberately tiny stemmer: plural and past-tense endings only."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def alnum(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch.isalnum())


def plate_marker(text: str) -> str:
    return f"plate:{alnum(text)}"


def id_marker(text: str) -> str:
    return f"id:{alnum(text)}"


def is_plate(text: str) -> bool:
    return PLATE_RE.fullmatch(text.strip()) is not None


def words_of(text: str) -> list[str]:
    """Stemmed, stop-word-free words of a phrase, for matching a name in a document."""
    return [stem(w) for w in WORD_RE.findall(text.lower()) if w not in STOP_WORDS]


@dataclass
class IndexedDocument:
    doc: Document
    text: str
    """Title and body joined — the string every span below indexes into."""

    length: int
    token_spans: list[tuple[int, int]] = field(default_factory=list)
    marker_spans: dict[str, list[tuple[int, int]]] = field(default_factory=dict)


@dataclass
class Index:
    documents: list[IndexedDocument]
    postings: dict[str, dict[int, list[int]]]
    markers: dict[str, dict[int, int]]
    average_length: float

    @property
    def size(self) -> int:
        return len(self.documents)

    def document_frequency_word(self, word: str) -> int:
        return len(self.postings.get(word, ()))


def _mask(text: str, spans: list[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in spans:
        for i in range(start, end):
            chars[i] = " "
    return "".join(chars)


def analyze(text: str) -> tuple[list[str], list[tuple[int, int]], dict[str, list[tuple[int, int]]]]:
    """Words with their character spans, plus plate and identifier markers with theirs."""
    markers: dict[str, list[tuple[int, int]]] = defaultdict(list)
    covered: list[tuple[int, int]] = []
    for match in PLATE_RE.finditer(text):
        markers[plate_marker(match.group())].append(match.span())
        covered.append(match.span())
    masked = _mask(text, covered)
    for match in ID_RE.finditer(masked):
        markers[id_marker(match.group())].append(match.span())
        covered.append(match.span())
    masked = _mask(text, covered)
    tokens: list[str] = []
    spans: list[tuple[int, int]] = []
    lowered = masked.lower()
    for match in WORD_RE.finditer(lowered):
        word = match.group()
        if word in STOP_WORDS:
            continue
        tokens.append(stem(word))
        spans.append(match.span())
    return tokens, spans, dict(markers)


def build_index(documents: tuple[Document, ...] | list[Document]) -> Index:
    indexed: list[IndexedDocument] = []
    postings: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    markers: dict[str, dict[int, int]] = defaultdict(dict)
    for number, document in enumerate(documents):
        text = f"{document.title}. {document.body}"
        tokens, spans, found = analyze(text)
        entry = IndexedDocument(
            doc=document,
            text=text,
            length=max(len(tokens), 1),
            token_spans=spans,
            marker_spans=found,
        )
        indexed.append(entry)
        for position, token in enumerate(tokens):
            postings[token][number].append(position)
        for marker, where in found.items():
            markers[marker][number] = len(where)
    total = sum(entry.length for entry in indexed)
    return Index(
        documents=indexed,
        postings={word: dict(docs) for word, docs in postings.items()},
        markers=dict(markers),
        average_length=(total / len(indexed)) if indexed else 1.0,
    )
