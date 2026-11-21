"""Context-driven retrieval: rank documents by how much of a *context* they bear on.

A keyword search takes the words the user typed. Part C takes the whole neighbourhood the
databases discovered — the vehicle's plate in every spelling, its policy, FIR and claim
numbers, its owner, insurer, police station, surveyor and officer names, the places it was
seen — and asks which documents bear on it. Each element of that context is an **atom** with a
weight set by how directly the structured evidence ties it to the query:

* a **plate** or **identifier** atom is a key: a document that cites it is *about* that
  entity, so it counts as **linked** evidence;
* a **phrase** atom is a name (a person, an organisation, a place): a document that mentions
  it is *related* — plausible and worth showing, but it may be about someone else with the
  same name or the same insurer;
* a **word** atom is topical vocabulary from the query (``theft``, ``challan``).

Scoring is BM25 per atom (term-frequency saturation, length normalisation, inverse document
frequency) multiplied by the atom's weight, summed over atoms. Every number is reproducible
from the atoms listed in the hit, which is what lets a reviewer see *why* a document was
integrated with a structured answer.
"""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from documents.index import (
    Index,
    IndexedDocument,
    alnum,
    id_marker,
    is_plate,
    plate_marker,
    words_of,
)
from documents.model import Document

K1: Final[float] = 1.2
B: Final[float] = 0.4
LINK_MAX_SHARE: Final[float] = 0.05
LINK_MIN_DF: Final[int] = 12
SNIPPET_RADIUS: Final[int] = 130
MAX_SNIPPETS: Final[int] = 2

type AtomKind = Literal["plate", "identifier", "phrase", "word"]


@dataclass(frozen=True)
class Atom:
    """One element of the context, as the retriever will look for it."""

    kind: AtomKind
    text: str
    weight: float
    origin: str = ""
    """Where the context got it, e.g. ``rto.owner.owner_full_name`` or ``query``."""

    direct: bool = False
    """Ties the document to *this* entity (a key), not merely to its surroundings."""

    entity: str = ""
    """What kind of entity a phrase or identifier is (person, organisation, place, identifier)."""


@dataclass(frozen=True)
class AtomMatch:
    atom: Atom
    count: int
    document_frequency: int
    contribution: float
    specific: bool = False
    """A key cited by few documents: evidence about one entity, not shared vocabulary."""


@dataclass(frozen=True)
class Snippet:
    text: str
    marks: tuple[tuple[int, int], ...]

    @property
    def html(self) -> str:
        out: list[str] = []
        cursor = 0
        for start, end in self.marks:
            out.append(html.escape(self.text[cursor:start]))
            out.append(f"<mark>{html.escape(self.text[start:end])}</mark>")
            cursor = end
        out.append(html.escape(self.text[cursor:]))
        return "".join(out)


@dataclass(frozen=True)
class Hit:
    document: Document
    score: float
    coverage: float
    linked: bool
    matches: tuple[AtomMatch, ...]
    snippets: tuple[Snippet, ...] = field(default=())


def _idf(total: int, frequency: int) -> float:
    return math.log(1.0 + (total - frequency + 0.5) / (frequency + 0.5))


def _saturate(count: int, length: int, average: float) -> float:
    norm = 1.0 - B + B * (length / average)
    return count * (K1 + 1.0) / (count + K1 * norm)


def _positions(index: Index, words: Sequence[str]) -> dict[int, list[int]]:
    """Documents (with start positions) where the words occur adjacently, in order."""
    if not words:
        return {}
    first = index.postings.get(words[0], {})
    found: dict[int, list[int]] = {}
    for number, starts in first.items():
        later = [set(index.postings.get(word, {}).get(number, ())) for word in words[1:]]
        hits = [
            start
            for start in starts
            if all((start + offset) in positions for offset, positions in enumerate(later, 1))
        ]
        if hits:
            found[number] = hits
    return found


def _match(index: Index, atom: Atom) -> dict[int, list[tuple[int, int]]]:
    """Document number → character spans of every occurrence of the atom."""
    out: dict[int, list[tuple[int, int]]] = {}
    marker = None
    if atom.kind == "plate" or (atom.kind == "identifier" and is_plate(atom.text)):
        marker = plate_marker(atom.text)
    elif atom.kind == "identifier":
        marker = id_marker(atom.text)
    if marker is not None and marker in index.markers:
        for number in index.markers[marker]:
            out[number] = list(index.documents[number].marker_spans[marker])
        return out
    if atom.kind == "plate":
        return out
    if atom.kind in {"plate", "identifier"} and not alnum(atom.text):
        return out
    words = words_of(atom.text)
    for number, starts in _positions(index, words).items():
        spans = index.documents[number].token_spans
        out[number] = [(spans[s][0], spans[s + len(words) - 1][1]) for s in starts]
    return out


def search(
    index: Index,
    atoms: Sequence[Atom],
    *,
    limit: int = 10,
    min_coverage: float = 0.0,
    min_entities: int = 0,
    anchor_entities: frozenset[str] = frozenset(),
    topic_terms: frozenset[str] = frozenset(),
) -> list[Hit]:
    """Documents ranked by weighted BM25 over the atoms.

    A document that cites a key atom (and the key is specific to one entity) is **linked** and
    always kept. Any other document is kept only if it bears enough on the context:
    ``min_coverage`` of the total atom weight, and at least ``min_entities`` *distinct named
    entities* (people, organisations, places, identifiers) — so a document that merely shares
    a city name with a rich context is not integrated, while one naming the same police
    station *and* the same insurer is. ``anchor_entities`` further requires one of the matched
    entities to be of a listed kind — two places are a coincidence of geography, a person or an
    organisation is a correlation. When the query names a topic, related documents must
    contain topical vocabulary. A document naming only other plates is excluded.
    """
    if index.size == 0 or not atoms:
        return []
    unique: dict[tuple[str, str], Atom] = {}
    for atom in atoms:
        key = (atom.kind, alnum(atom.text))
        held = unique.get(key)
        if held is None or atom.weight > held.weight:
            unique[key] = atom
    total_weight = sum(atom.weight for atom in unique.values()) or 1.0
    context_plates = {plate_marker(a.text) for a in unique.values() if a.kind == "plate"}
    topics = {word for term in topic_terms for word in words_of(term)}
    topical_docs = {doc for word in topics for doc in index.postings.get(word, {})}

    per_doc: dict[int, list[AtomMatch]] = {}
    spans_per_doc: dict[int, list[tuple[float, tuple[int, int]]]] = {}
    # A key cited by a large share of the repository (a statute section every challan
    # carries) is vocabulary, not a link to one entity.
    ceiling = max(LINK_MIN_DF, int(index.size * LINK_MAX_SHARE))
    for atom in unique.values():
        occurrences = _match(index, atom)
        frequency = len(occurrences)
        if frequency == 0:
            continue
        idf = _idf(index.size, frequency)
        for number, spans in occurrences.items():
            entry = index.documents[number]
            saturation = _saturate(len(spans), entry.length, index.average_length)
            contribution = atom.weight * idf * saturation
            per_doc.setdefault(number, []).append(
                AtomMatch(
                    atom,
                    len(spans),
                    frequency,
                    round(contribution, 4),
                    specific=atom.direct and (atom.kind == "plate" or frequency <= ceiling),
                )
            )
            spans_per_doc.setdefault(number, []).extend((atom.weight, span) for span in spans)

    hits: list[Hit] = []
    for number, matches in per_doc.items():
        matched_weight = sum(m.atom.weight for m in matches)
        coverage = matched_weight / total_weight
        linked = any(m.specific for m in matches)
        entry = index.documents[number]
        if not linked:
            named = [m for m in matches if m.atom.kind in {"phrase", "identifier"}]
            distinct = {alnum(m.atom.text) for m in named}
            anchored = not anchor_entities or any(m.atom.entity in anchor_entities for m in named)
            cited_plates = {marker for marker in entry.marker_spans if marker.startswith("plate:")}
            if (
                coverage < min_coverage or len(distinct) < min_entities or not anchored
                or (topics and number not in topical_docs)
                or (context_plates and cited_plates and cited_plates.isdisjoint(context_plates))
            ):
                continue
        hits.append(
            Hit(
                document=entry.doc,
                score=round(sum(m.contribution for m in matches), 4),
                coverage=round(coverage, 4),
                linked=linked,
                matches=tuple(sorted(matches, key=lambda m: -m.contribution)),
                snippets=_snippets(entry, spans_per_doc[number]),
            )
        )
    hits.sort(key=lambda h: (-h.score, h.document.doc_id))
    return hits[:limit]


def _snippets(
    entry: IndexedDocument, weighted_spans: list[tuple[float, tuple[int, int]]]
) -> tuple[Snippet, ...]:
    """Up to two windows around the heaviest matches, with every match inside marked."""
    ordered = sorted(weighted_spans, key=lambda item: (-item[0], item[1]))
    text = entry.text
    taken: list[tuple[int, int]] = []
    snippets: list[Snippet] = []
    for _weight, (start, end) in ordered:
        if any(lo <= start < hi for lo, hi in taken) or len(snippets) >= MAX_SNIPPETS:
            continue
        lo = max(0, start - SNIPPET_RADIUS)
        hi = min(len(text), end + SNIPPET_RADIUS)
        taken.append((lo, hi))
        window = text[lo:hi]
        marks = tuple(
            sorted(
                {
                    (s - lo, e - lo)
                    for _w, (s, e) in weighted_spans
                    if s >= lo and e <= hi
                }
            )
        )
        prefix = "…" if lo > 0 else ""
        suffix = "…" if hi < len(text) else ""
        shift = len(prefix)
        snippets.append(
            Snippet(
                text=f"{prefix}{window}{suffix}",
                marks=_merge(tuple((s + shift, e + shift) for s, e in marks)),
            )
        )
    return tuple(snippets)


def _merge(marks: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(marks):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)
