"""The fixed rule vocabulary. A rule is data chosen from these menus, never code.

Features are computed from native source records and operator plate evidence only.
No feature names a benchmark label, entity, split or expected value, so no rule can
read one: an unknown feature name is refused when a rule is parsed.
"""

from __future__ import annotations

from typing import Literal

type Value = str | float | None
type Case = dict[str, Value]

FEATURES: dict[str, str] = {
    "image.state": "Integrity-checked stored image OCR state",
    "image.value": "Canonical plate read from the stored image",
    "context.agreement": "Independent descriptive context supports the RTO identity",
    "field": "Target field: make, model, colour or body",
    "source": "Registry holding the value (anpr or rto)",
    "relation": "Native relation holding the value",
    "value.raw": "Recorded value exactly as stored",
    "value.normalized": "Uppercase, separators as spaces, whitespace collapsed",
    "value.tokens": "Normalized tokens, space-separated",
    "lookup.state": (
        "Dictionary result: missing, canonical, alias, ambiguous, multiple, partial, "
        "fuzzy or unknown"
    ),
    "lookup.safe_typo": "Unique one-edit or adjacent-transposition dictionary spelling (yes/no)",
    "lookup.plausible": "Unknown alphabetic value without recognized fragments (yes/no)",
    "lookup.family": "Known make/model family: compatible, mismatch or unknown",
    "lookup.parsed_make": "Leading make parsed separately from the model text",
    "lookup.candidate": "Dictionary value named by the phrase cover or fuzzy match",
    "lookup.matched": "Dictionary phrase(s) found in the value",
    "lookup.residue": "Tokens no dictionary phrase explains",
    "lookup.alternatives": "Competing dictionary values, |-separated",
    "lookup.score": "Best fuzzy score (0.5 x Levenshtein + 0.5 x Jaro-Winkler)",
    "context.make": "Dictionary make recorded on the same native row (for model rules)",
    "witness.state": (
        "Independent witness: linked, missing, unusable, conflict, ambiguous_link "
        "(a rival plate within the margin), no_link, unavailable or not_held"
    ),
    "witness.value": "Witness's dictionary value for this field (e.g. the RTO colour)",
    "witness.raw": "Witness value(s) as stored",
    "witness.source": "Registry supplying the witness",
    "witness.link": "Plate link to the witness: exact or approximate",
    "witness.link_distance": "OCR-weighted plate edit distance of the link",
    "witness.link_origin": "Plate evidence used for the link: recorded, typed, ocr or correction",
    "witness.make": "Dictionary make on the witness record",
}
NUMERIC_FEATURES = frozenset({"lookup.score", "witness.link_distance"})

type Operator = Literal[
    "equals",
    "not_equals",
    "in",
    "is_missing",
    "is_present",
    "starts_with",
    "has_token",
    "at_least",
    "at_most",
    "same_as",
    "differs_from",
]
OPERATORS: dict[Operator, str] = {
    "equals": "is exactly the text",
    "not_equals": "is present and is not the text",
    "in": "is one of the |-separated texts",
    "is_missing": "has no value",
    "is_present": "has a value",
    "starts_with": "starts with the text",
    "has_token": "contains the whole token",
    "at_least": "is a number at least",
    "at_most": "is a number at most",
    "same_as": "equals another feature (both present)",
    "differs_from": "differs from another feature (both present)",
}
TEXT_OPERATORS = frozenset({"equals", "not_equals", "in", "starts_with", "has_token"})
NUMBER_OPERATORS = frozenset({"at_least", "at_most"})
UNARY_OPERATORS = frozenset({"is_missing", "is_present"})
FEATURE_OPERATORS = frozenset({"same_as", "differs_from"})

type Action = Literal[
    "keep",
    "unverified",
    "missing",
    "unresolved",
    "conflict",
    "propose_candidate",
    "propose_witness",
    "propose_value",
]
ACTIONS: dict[Action, str] = {
    "keep": "Clean: no change",
    "unverified": "Unknown but plausible: unverified, no change",
    "missing": "Missing context: stays unknown, nothing invented",
    "unresolved": "Unresolved anomaly: no change",
    "conflict": "Context conflict: no change, needs review",
    "propose_candidate": "Propose the dictionary candidate (lookup.candidate)",
    "propose_witness": "Propose the witness's dictionary value (witness.value)",
    "propose_value": "Propose a named dictionary value",
}

type Status = Literal["clean", "missing", "unresolved", "conflict", "proposed", "unverified"]
STATUS_LABELS: dict[Status, str] = {
    "clean": "Clean",
    "unverified": "Unknown but plausible (unverified)",
    "missing": "Missing context (unknown)",
    "unresolved": "Unresolved anomaly",
    "conflict": "Context conflict",
    "proposed": "Proposed correction",
}
