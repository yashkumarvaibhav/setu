"""Tokenization and the domain thesaurus (`SETU-0020`, `§8.2`, `C§4.6`).

`Lsim`'s first three steps. Without them the linguistic matcher compares
``veh_reg_num`` against ``registration_mark`` as two opaque strings and finds almost
nothing in common — which is the whole difficulty `H1` designs in: five sources, five
names for one column, and no two of them sharing a word.

    registration_mark  ->  [registration, mark]      ->  {registration, number}
    veh_reg_num        ->  [veh, reg, num]           ->  {vehicle, registration, number}
    vehicle_regn       ->  [vehicle, regn]           ->  {vehicle, registration, number}
    plate_text         ->  [plate, text]             ->  {registration, number, text}
    vehicle_id         ->  [vehicle, id]             ->  {vehicle}

The thesaurus is **hand-written and published** (`§22`, `D-006`): no learned embedding
decides that ``regn`` means ``registration``, because Part A has to be the deterministic
baseline Part B is measured against, and because a matcher whose vocabulary nobody can
read cannot be argued with in a review screen (`§8.3`).

Two design notes worth keeping.

``id`` is a stop token **only when it is not alone** (`C§4.6` step 3). Dropping it from
``vehicle_id`` leaves ``vehicle``, which is right; dropping it from a bare ``id`` leaves
nothing, and an empty token set matches everything equally badly.

Expansion is **transitive but bounded**. ``regn -> registration`` and
``mark -> number`` are each one hop; applying the table until nothing changes would let a
long synonym chain quietly relate two unrelated words, so it runs once over the table and
then once more over what that produced, and no further.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

SPLIT = re.compile(r"[^A-Za-z0-9]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
DIGITS = re.compile(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")

ABBREVIATIONS: Final[dict[str, str]] = {
    "veh": "vehicle",
    "vehicles": "vehicle",
    "reg": "registration",
    "num": "number",
    "no": "number",
    "nbr": "number",
    "dt": "date",
    "amt": "amount",
    "qty": "quantity",
    "addr": "address",
    "pin": "pincode",
    "cert": "certificate",
    "auth": "authority",
    "ins": "insurance",
    "pol": "policy",
    "stat": "status",
    "kg": "weight",
    "kmph": "speed",
    "inr": "amount",
    "upto": "until",
}
"""Abbreviation to full word (`C§4.6` step 2).

Every entry is a form that actually appears in `§4`'s five schemas or in `§7`. A thesaurus
padded with plausible entries nobody's data uses inflates `Lsim` on pairs it was never
tested against, and the gold set would not catch it.
"""

ACRONYMS: Final[dict[str, tuple[str, ...]]] = {
    "puc": ("pollution", "under", "control"),
    "rto": ("regional", "transport", "office"),
    "fir": ("first", "information", "report"),
    "hp": ("hypothecation",),
    "irdai": ("insurance", "regulatory", "development", "authority"),
    "anpr": ("automatic", "number", "plate", "recognition"),
    "morth": ("ministry", "road", "transport", "highways"),
    "ocr": ("optical", "character", "recognition"),
    "vrn": ("vehicle", "registration", "number"),
    # "regn" abbreviates "registration number" on an Indian RC, not "registration"
    # alone — a domain fact, and the reason it sits here rather than in ABBREVIATIONS.
    "regn": ("registration", "number"),
}
"""`H5` — the acronyms `§5` names, expanded to their words.

`puc` against `pollution_under_control` is zero on edit distance and one on token overlap;
without this table the thesaurus step is decorative.
"""

SYNONYMS: Final[dict[str, tuple[str, ...]]] = {
    "mark": ("number",),
    "plate": ("registration", "number"),
    "regd": ("registration",),
    "insurer": ("insurance",),
    "premium": ("amount",),
    "challan": ("penalty",),
    "scrappage": ("scrap",),
    "scrapped": ("scrap",),
    "theft": ("stolen",),
    "hulk": ("scrap",),
    "financier": ("finance",),
    "fitness": ("roadworthiness",),
    "seen": ("sighting", "observed"),
    "read": ("capture",),
    "captured": ("capture",),
    "opened": ("open",),
    # A case's resolution IS its status. Safe to relate here because blocking is
    # recall-oriented: putting Adverse.resolution in the same block as the three
    # columns called "status" (H13) is what lets the matcher be SHOWN rejecting two
    # of them. Precision is the score's job and the constraint gate's, not the block's.
    "resolution": ("status",),
    "resolved": ("status",),
    # A case reference IS a reference number. Without this, theft.fir_no and
    # scrappage.cert_no share no token with Adverse.reference and both true
    # correspondences are blocked out before scoring — measured, not assumed.
    "reference": ("number",),
    "reported": ("report",),
    "issued": ("issue",),
}
"""Synonyms (`C§4.6` step 4's "synonym hit").

Directional on purpose: a token expands to its synonyms, and the comparison is symmetric
because both sides expand. Making the table symmetric as data would double it and make an
asymmetry a silent bug rather than a visible omission.
"""

STOP_TOKENS: Final[frozenset[str]] = frozenset({"the", "of", "a", "an", "in", "to"})
"""Always dropped. Short, because a stop list is a way to lose signal quietly."""

CONDITIONAL_STOP: Final[frozenset[str]] = frozenset({"id", "code", "ref", "key"})
"""Dropped only when other tokens survive (`C§4.6` step 3).

``vehicle_id`` should reduce to ``vehicle``; a bare ``id`` must not reduce to nothing,
because an empty token set is equally similar to everything.
"""


def tokenize(name: str) -> tuple[str, ...]:
    """Split an attribute name on separators, case changes and digit boundaries.

    ``registration_mark -> (registration, mark)``, ``ocrConfidence -> (ocr, confidence)``,
    ``line1 -> (line, 1)``.
    """
    parts: list[str] = []
    for chunk in SPLIT.split(name):
        if not chunk:
            continue
        for piece in CAMEL.split(chunk):
            for atom in DIGITS.split(piece):
                if atom:
                    parts.append(atom.lower())
    return tuple(parts)


def _expand_once(token: str) -> tuple[str, ...]:
    if token in ACRONYMS:
        return ACRONYMS[token]
    expanded = ABBREVIATIONS.get(token, token)
    return (expanded, *SYNONYMS.get(expanded, ()))


def expand(tokens: Iterable[str]) -> frozenset[str]:
    """Apply the thesaurus, bounded to two hops (`C§4.6` step 2).

    Two rather than "until stable": one hop resolves ``regn -> registration``, a second
    picks up a synonym of the expansion (``plate -> registration -> ...``), and anything
    further would let a chain relate two words no reader would call synonyms.
    """
    first: set[str] = set()
    for token in tokens:
        first.update(_expand_once(token))
    second: set[str] = set()
    for token in first:
        second.update(_expand_once(token))
    return frozenset(first | second)


def drop_stops(tokens: Iterable[str]) -> frozenset[str]:
    """`C§4.6` step 3 — and never down to the empty set."""
    kept = {t for t in tokens if t not in STOP_TOKENS}
    survivors = kept - CONDITIONAL_STOP
    return frozenset(survivors if survivors else kept)


def token_set(name: str) -> frozenset[str]:
    """An attribute name as the linguistic matcher sees it: tokenized, expanded, filtered."""
    return drop_stops(expand(tokenize(name)))


def qualified_token_set(relation: str, attribute: str) -> frozenset[str]:
    """The attribute's tokens plus its relation's — `C§4.4` counts context as evidence.

    ``policy.start_dt`` and ``plate_reads.captured_at`` are both dates; the relation name
    is what separates a policy date from a sighting timestamp when the attribute names
    alone are uninformative.
    """
    return token_set(attribute) | token_set(relation)
