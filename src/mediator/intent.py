"""Reading a context query: which vehicles it names, and which words it asks about.

Part A took a structured request; Part C accepts a line an operator would actually type —
``ZZ0AAA0005 stolen vehicle claim`` or ``why was ZZ 0A AA 0009 fined``. This module splits
such a line into the two things the rest of federation needs and nothing more: the **plates**
it names (canonicalised exactly as `§11.1` does, never repaired) and the **words** it asks
about.

The words are expanded through a small, declared thesaurus of the domain's own vocabulary:
"stolen" is written ``theft`` and ``FIR`` in the registries and ``stolen`` in a bulletin,
"fine" is a ``challan``. The expansion is data, not a model: every added word is listed in the
response beside the user's own, so a reviewer can see which words came from the operator and
which from the thesaurus, and weights the two differently (`ContextQuery.expansions`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from common.context import MAX_TERM_LENGTH, MAX_TERMS
from common.query import MAX_IN_VALUES
from common.vocabulary import PlateFormat
from documents.index import PLATE_RE, STOP_WORDS, alnum
from mediator.normalize import canon_vrn
from mediator.reformulate import CANONICAL_GROUPS, plate_literals

# A string that is shaped like a plate (two letters, a run of letters and digits, four digits)
# but is not one: OCR damage such as `ZZ OA AA 0005`. It is reported, never repaired — `§12.1`
# resolves a damaged plate against the registry with corroboration, and this page does not.
NEAR_PLATE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2}(?:[\s-]?[A-Za-z0-9]){4,6}[\s-]?\d{4}(?![A-Za-z0-9])"
)

# What an operator types → the words the registries and the documents use for it.
INTENTS: Final[dict[str, tuple[str, ...]]] = {
    "stolen": ("theft", "fir", "recovered", "recovery", "investigation", "lookout"),
    "theft": ("stolen", "fir", "recovered", "recovery", "investigation", "lookout"),
    "recovered": ("recovery", "theft", "fir"),
    "scrapped": ("scrappage", "scrap", "hulk", "certificate", "facility", "inspection"),
    "scrap": ("scrappage", "scrapped", "hulk", "certificate", "facility", "inspection"),
    "uninsured": ("insurance", "policy", "lapsed", "expired", "cover", "challan"),
    "insured": ("insurance", "policy", "cover", "insurer"),
    "insurance": ("policy", "insurer", "cover", "claim"),
    "expired": ("lapsed", "policy", "insurance", "cover"),
    "claim": ("surveyor", "assessment", "settlement", "insurer", "policy"),
    "claims": ("claim", "surveyor", "assessment", "settlement", "insurer"),
    "fine": ("challan", "penalty", "payment", "notice"),
    "fined": ("challan", "penalty", "payment", "notice"),
    "challan": ("penalty", "payment", "notice", "section"),
    "speed": ("overspeed", "violation", "notice", "camera", "limit"),
    "speeding": ("overspeed", "violation", "notice", "camera", "limit"),
    "owner": ("transfer", "registration", "hypothecation", "financier"),
    "transfer": ("owner", "registration", "ownership", "sale"),
    "loan": ("hypothecation", "financier", "lien"),
    "finance": ("hypothecation", "financier", "lien"),
    "enforcement": ("case", "dossier", "officer", "action", "escalated"),
    "case": ("enforcement", "dossier", "officer", "action"),
}

QUERY_FILLER: Final[frozenset[str]] = frozenset(
    (  # noqa: SIM905
        "show find get tell about why what when where how who does did has have is are was were "
        "me please vehicle vehicles car number plate registration information info details give "
        "context related everything anything"
    ).split()
)


@dataclass(frozen=True)
class ContextQuery:
    raw: str
    plates: tuple[str, ...]
    """Canonical (compact upper) plates the query names, in the order written."""

    words: tuple[str, ...]
    """The user's own content words."""

    expansions: tuple[str, ...]
    """Words the thesaurus added. Weighted below the user's own."""

    unresolved: tuple[str, ...] = ()
    """Plate-shaped strings that are not an exact plate (OCR-damaged): never repaired here."""

    @property
    def terms(self) -> tuple[str, ...]:
        return (*self.words, *self.expansions)

    @property
    def document_topics(self) -> frozenset[str]:
        """Only recognized domain topics constrain related documents, rather than names."""
        topics: set[str] = set()
        for word in self.words:
            if word in INTENTS:
                topics.add(word)
                topics.update(INTENTS[word])
        return frozenset(topics.intersection(self.terms))


def _looks_like_damaged_plate(text: str) -> bool:
    """Upper-case, plate-length, and a digit-or-OCR-lookalike where the RTO digit belongs.

    Deliberately narrow: a word followed by a year ("stolen 2026") must stay a word.
    """
    canon = canon_vrn(text)
    groups = [g for g in re.split(r"[\s-]+", text.strip()) if g]
    # A real plate has a digit before its four-digit number, or at least three groups
    # ("ZZ OA AA 0005"); a word and a year ("STOLEN 2026") has neither.
    structured = any(ch.isdigit() for ch in canon[:-4]) or len(groups) >= 3
    return (
        text == text.upper()
        and 9 <= len(canon) <= 11
        and canon[2] in "0123456789OISBZ"
        and structured
    )


class InvalidContextQuery(ValueError):
    """A context query cannot be sent to the registries."""


class EmptyQuery(InvalidContextQuery):
    """The line names no vehicle and no word — there is nothing to seed a discovery from."""


def parse_context_query(raw: str) -> ContextQuery:
    text = raw.strip()
    if not text:
        raise EmptyQuery("type a plate, a name or a topic — an empty query seeds nothing")
    plates: list[str] = []
    unresolved: list[str] = []
    spans: list[tuple[int, int]] = []
    for match in PLATE_RE.finditer(text):
        canon = canon_vrn(match.group())
        spans.append(match.span())
        if CANONICAL_GROUPS.fullmatch(canon) is None:
            unresolved.append(match.group())
        elif canon not in plates:
            plates.append(canon)
    # Every format produces the same set size: one declared spelling for legacy keys,
    # or all supported spellings for newer formats. Bound the expanded request.
    key_count = sum(len(plate_literals(plate, PlateFormat.COMPACT_UPPER)) for plate in plates)
    if key_count > MAX_IN_VALUES:
        raise InvalidContextQuery("too many plate spellings for one query; use fewer plates")
    for match in NEAR_PLATE_RE.finditer(text):
        if any(lo <= match.start() < hi for lo, hi in spans):
            continue
        if not _looks_like_damaged_plate(match.group()):
            continue
        unresolved.append(match.group())
        spans.append(match.span())
    masked = list(text)
    for start, end in spans:
        for i in range(start, end):
            masked[i] = " "
    words: list[str] = []
    for token in re.findall(r"[a-z0-9]+", "".join(masked).lower()):
        if (
            len(token) < 3
            or token in STOP_WORDS
            or token in QUERY_FILLER
            or token.isdigit()
            or token in words
        ):
            continue
        if len(token) > MAX_TERM_LENGTH:
            raise InvalidContextQuery(
                f"a context term must be at most {MAX_TERM_LENGTH} characters"
            )
        words.append(token)
        if len(words) > MAX_TERMS:
            raise InvalidContextQuery(f"use at most {MAX_TERMS} distinct context terms per query")
    expansions: list[str] = []
    for word in words:
        for extra in INTENTS.get(word, ()):
            if extra not in words and extra not in expansions:
                expansions.append(extra)
    if not plates and not words:
        raise EmptyQuery(
            "the query names no exact plate and no content word"
            + (f" ({', '.join(unresolved)} is not an exact plate)" if unresolved else "")
        )
    return ContextQuery(
        raw=text,
        plates=tuple(plates),
        words=tuple(words),
        expansions=tuple(expansions[: MAX_TERMS - len(words)]),
        unresolved=tuple(alnum(item).upper() for item in unresolved),
    )
