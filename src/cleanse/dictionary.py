"""Versioned make/model/colour/body dictionaries with longest-phrase lookup (SETU-0069).

Lookup is deterministic and explainable. Exact phrase cover comes first; only an
uncovered value is compared fuzzily, with the existing record-measure library. A lookup
never decides a correction: it produces token features that the RDR rules read.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from dataclasses import field as data_field
from pathlib import Path
from typing import Literal

from record_match import measures

FIELDS = ("make", "model", "colour", "body")
FUZZY_MEASURES = ("levenshtein", "jaro_winkler", "jaro", "ratcliff_obershelp")
SEPARATORS = re.compile(r"[_\-./,]+")

type LookupState = Literal[
    "missing", "canonical", "alias", "ambiguous", "multiple", "partial", "fuzzy", "unknown"
]


def normalize(raw: str | None) -> str | None:
    """Uppercase, separators to spaces, whitespace collapsed. None for absent/blank."""
    if raw is None:
        return None
    text = " ".join(SEPARATORS.sub(" ", raw.upper()).split())
    return text or None


def tokens(raw: str | None) -> tuple[str, ...]:
    text = normalize(raw)
    return tuple(text.split()) if text else ()


@dataclass(frozen=True)
class Phrase:
    kind: Literal["canonical", "alias", "ambiguous"]
    text: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class FieldDictionary:
    field: str
    canonical: tuple[str, ...]
    aliases: dict[str, str]
    ambiguous: dict[str, tuple[str, ...]]
    phrases: dict[tuple[str, ...], Phrase]
    longest: int


@dataclass(frozen=True)
class FuzzyConfig:
    measures: tuple[str, ...]
    weights: tuple[float, ...]
    min_score: float
    min_margin: float


@dataclass(frozen=True)
class Lookup:
    """Token features of one value. `candidate` is a dictionary value, never free text."""

    field: str
    raw: str | None
    normalized: str | None
    tokens: tuple[str, ...]
    state: LookupState
    candidate: str | None
    matched: str | None
    residue: tuple[str, ...]
    alternatives: tuple[str, ...]
    score: float | None
    competitors: tuple[tuple[str, float], ...]
    explanation: str
    safe_typo: bool = False
    plausible: bool = False
    family_state: str = "unknown"
    parsed_make: str | None = None


@dataclass(frozen=True)
class Dictionaries:
    version: str
    digest: str
    fuzzy: FuzzyConfig
    fields: dict[str, FieldDictionary]
    model_families: dict[str, tuple[str, ...]] = data_field(default_factory=dict)

    def canonical(self, field: str) -> tuple[str, ...]:
        return self.fields[field].canonical

    def similarity(self, left: str, right: str) -> float:
        total = 0.0
        for name, weight in zip(self.fuzzy.measures, self.fuzzy.weights, strict=True):
            value = getattr(measures, name)(left, right).value
            total += weight * float(value or 0)
        return total

    @staticmethod
    def one_edit(left: str, right: str) -> bool:
        """One ordinary edit or one adjacent transposition, with no learned costs."""
        if left == right:
            return True
        if abs(len(left) - len(right)) > 1:
            return False
        if len(left) == len(right):
            diff = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
            return len(diff) == 1 or (
                len(diff) == 2
                and diff[1] == diff[0] + 1
                and left[diff[0]] == right[diff[1]]
                and left[diff[1]] == right[diff[0]]
            )
        short, long = sorted((left, right), key=len)
        return any(long[:i] + long[i + 1 :] == short for i in range(len(long)))

    def safe_near(self, field: str, text: str, candidate: str | None) -> bool:
        if not candidate or len(text.replace(" ", "")) < 4:
            return False
        near = {
            p.values[0]
            for p in self.fields[field].phrases.values()
            if p.kind != "ambiguous" and self.one_edit(text, p.text)
        }
        scored = self._fuzzy(self.fields[field], text)
        return (
            near == {candidate}
            and bool(scored)
            and scored[0][0] == candidate
            and (len(scored) == 1 or scored[0][1] - scored[1][1] >= self.fuzzy.min_margin)
        )

    def lookup(self, field: str, raw: str | None, *, context_make: str | None = None) -> Lookup:
        result = self._lookup(field, raw)
        if result.state == "partial" and self.safe_near(
            field, result.normalized or "", result.candidate
        ):
            result = replace(
                result,
                state="fuzzy",
                explanation=result.explanation + " Whole spelling is a unique bounded edit.",
            )
        safe = result.state == "fuzzy" and self.safe_near(
            field, result.normalized or "", result.candidate
        )
        parsed_make = None
        if field == "model" and result.state not in ("canonical", "alias", "missing", "ambiguous"):
            words = result.tokens
            # Elementise a leading make phrase separately from the model. Never drop residue.
            for size in range(len(words) - 1, 0, -1):
                prefix = self.lookup("make", " ".join(words[:size]))
                make_ok = prefix.state in ("canonical", "alias") or (
                    prefix.state == "fuzzy"
                    and self.safe_near("make", prefix.normalized or "", prefix.candidate)
                )
                if not make_ok or prefix.candidate not in self.model_families:
                    continue
                suffix = self._lookup("model", " ".join(words[size:]))
                suffix_safe = suffix.state == "fuzzy" and self.safe_near(
                    "model", suffix.normalized or "", suffix.candidate
                )
                if suffix.state not in ("canonical", "alias") and not suffix_safe:
                    continue
                parsed_make = prefix.candidate
                result = replace(
                    result,
                    state="alias" if suffix.state != "fuzzy" else "fuzzy",
                    candidate=suffix.candidate,
                    matched=(
                        f"{prefix.matched or prefix.normalized} + "
                        f"{suffix.matched or suffix.normalized}"
                    ),
                    residue=(),
                    score=suffix.score,
                    competitors=suffix.competitors,
                    explanation=(
                        f"Parsed leading make {prefix.raw!r} as {parsed_make}; "
                        f"model {suffix.raw!r} as {suffix.candidate}. No tokens discarded."
                    ),
                )
                safe = suffix_safe or prefix.state == "fuzzy"
                break
        family = "unknown"
        if field == "model" and result.candidate:
            owners = {
                make for make, models in self.model_families.items() if result.candidate in models
            }
            contexts = {m for m in (context_make, parsed_make) if m in self.model_families}
            if owners and contexts:
                family = "compatible" if contexts <= owners else "mismatch"
        plausible = (
            result.state == "unknown"
            and bool(result.normalized)
            and all(token.isalpha() for token in result.tokens)
            and not {"UNKNOWN", "UNREADABLE", "INVALID", "NULL", "NONE"}.intersection(result.tokens)
        )
        return replace(
            result,
            safe_typo=safe,
            plausible=plausible,
            family_state=family,
            parsed_make=parsed_make,
        )

    def _lookup(self, field: str, raw: str | None) -> Lookup:
        table = self.fields[field]
        text = normalize(raw)
        words = tuple(text.split()) if text else ()

        def result(
            state: LookupState,
            explanation: str,
            *,
            candidate: str | None = None,
            matched: str | None = None,
            residue: tuple[str, ...] = (),
            alternatives: tuple[str, ...] = (),
            score: float | None = None,
            competitors: tuple[tuple[str, float], ...] = (),
        ) -> Lookup:
            return Lookup(
                field,
                raw,
                text,
                words,
                state,
                candidate,
                matched,
                residue,
                alternatives,
                score,
                competitors,
                explanation,
            )

        if not words:
            return result("missing", "No recorded value: unknown, not a dictionary miss.")
        # Greedy left-to-right longest phrase cover.
        segments: list[Phrase] = []
        residue: list[str] = []
        i = 0
        while i < len(words):
            for size in range(min(table.longest, len(words) - i), 0, -1):
                phrase = table.phrases.get(words[i : i + size])
                if phrase is not None:
                    segments.append(phrase)
                    i += size
                    break
            else:
                residue.append(words[i])
                i += 1
        matched = " + ".join(p.text for p in segments) or None
        if segments and not residue and len(segments) == 1:
            only = segments[0]
            if only.kind == "ambiguous":
                return result(
                    "ambiguous",
                    f"'{only.text}' abbreviates several {field} values; context must decide.",
                    matched=only.text,
                    alternatives=only.values,
                )
            return result(
                only.kind,
                f"'{only.text}' is the dictionary {field} {only.values[0]}"
                + (" (alias)." if only.kind == "alias" else "."),
                candidate=only.values[0],
                matched=only.text,
            )
        values = sorted({v for p in segments for v in p.values})
        if segments and (len(values) > 1 or any(p.kind == "ambiguous" for p in segments)):
            return result(
                "multiple",
                f"Phrases name different {field} values: {', '.join(values)}.",
                matched=matched,
                residue=tuple(residue),
                alternatives=tuple(values),
            )
        scored = self._fuzzy(table, text or "")
        best = scored[0] if scored else None
        if segments and not residue:
            return result(
                "alias",
                f"Every phrase names {values[0]}.",
                candidate=values[0],
                matched=matched,
            )
        if segments:
            return result(
                "partial",
                f"'{matched}' names {values[0]}, but {' '.join(residue)} is unexplained.",
                candidate=values[0],
                matched=matched,
                residue=tuple(residue),
                score=best[1] if best else None,
                competitors=tuple(scored[:3]),
            )
        if best is not None:
            margin = best[1] - (scored[1][1] if len(scored) > 1 else 0.0)
            if best[1] >= self.fuzzy.min_score and margin >= self.fuzzy.min_margin:
                return result(
                    "fuzzy",
                    f"No exact phrase; nearest {field} {best[0]} scores {best[1]:.3f} "
                    f"(margin {margin:.3f}).",
                    candidate=best[0],
                    residue=words,
                    score=best[1],
                    competitors=tuple(scored[:3]),
                )
        return result(
            "unknown",
            f"No dictionary phrase and no {field} scores at least {self.fuzzy.min_score} "
            "with a clear margin.",
            residue=words,
            score=best[1] if best else None,
            competitors=tuple(scored[:3]),
        )

    def _fuzzy(self, table: FieldDictionary, text: str) -> list[tuple[str, float]]:
        best: dict[str, float] = {}
        for phrase in table.phrases.values():
            if phrase.kind == "ambiguous":
                continue
            score = self.similarity(text, phrase.text)
            value = phrase.values[0]
            best[value] = max(best.get(value, 0.0), score)
        return sorted(best.items(), key=lambda item: (-item[1], item[0]))


def _field(name: str, raw: object) -> FieldDictionary:
    if not isinstance(raw, dict) or set(raw) != {"canonical", "aliases", "ambiguous"}:
        raise ValueError(f"{name}: needs canonical, aliases and ambiguous")
    canonical, aliases, ambiguous = raw["canonical"], raw["aliases"], raw["ambiguous"]
    if (
        not isinstance(canonical, list)
        or not canonical
        or any(not isinstance(v, str) or normalize(v) is None for v in canonical)
        or len(set(canonical)) != len(canonical)
    ):
        raise ValueError(f"{name}: canonical values must be distinct nonblank strings")
    if not isinstance(aliases, dict) or any(
        not isinstance(k, str) or v not in canonical for k, v in aliases.items()
    ):
        raise ValueError(f"{name}: every alias must name a canonical value")
    if not isinstance(ambiguous, dict) or any(
        not isinstance(v, list) or len(v) < 2 or any(x not in canonical for x in v)
        for v in ambiguous.values()
    ):
        raise ValueError(f"{name}: an ambiguous phrase needs two or more canonical values")
    phrases: dict[tuple[str, ...], Phrase] = {}
    entries: list[Phrase] = (
        [Phrase("canonical", "", (v,)) for v in canonical]
        + [Phrase("alias", k, (v,)) for k, v in aliases.items()]
        + [Phrase("ambiguous", k, tuple(sorted(v))) for k, v in ambiguous.items()]
    )
    for entry, source in zip(entries, [*canonical, *aliases, *ambiguous], strict=True):
        key = tokens(source)
        if not key or key in phrases:
            raise ValueError(f"{name}: phrase {source!r} is blank or duplicated")
        phrases[key] = Phrase(entry.kind, " ".join(key), entry.values)
    return FieldDictionary(
        name,
        tuple(canonical),
        dict(aliases),
        {k: tuple(sorted(v)) for k, v in ambiguous.items()},
        phrases,
        max(len(k) for k in phrases),
    )


def parse_dictionaries(raw: object) -> Dictionaries:
    if not isinstance(raw, dict) or not {"version", "fuzzy", "fields"} <= set(raw):
        raise ValueError("dictionary file needs version, fuzzy and fields")
    version, fuzzy, fields = raw["version"], raw["fuzzy"], raw["fields"]
    if not isinstance(version, str) or not version:
        raise ValueError("dictionary version must be a nonblank string")
    if not isinstance(fields, dict) or set(fields) != set(FIELDS):
        raise ValueError(f"dictionary fields must be exactly {', '.join(FIELDS)}")
    if not isinstance(fuzzy, dict) or set(fuzzy) != {
        "measures",
        "weights",
        "min_score",
        "min_margin",
    }:
        raise ValueError("fuzzy needs measures, weights, min_score and min_margin")
    names, weights = fuzzy["measures"], fuzzy["weights"]
    if (
        not isinstance(names, list)
        or not isinstance(weights, list)
        or not names
        or len(names) != len(weights)
        or any(n not in FUZZY_MEASURES for n in names)
        or any(not isinstance(w, int | float) or w < 0 for w in weights)
        or abs(sum(weights) - 1) > 1e-9
    ):
        raise ValueError("fuzzy measures must be known names with weights summing to 1")
    bounds = (fuzzy["min_score"], fuzzy["min_margin"])
    if any(not isinstance(b, int | float) or not 0 <= b <= 1 for b in bounds):
        raise ValueError("fuzzy thresholds must be in [0,1]")
    digest = hashlib.sha256(
        json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    families = raw.get("model_families", {})
    if not isinstance(families, dict) or any(
        make not in fields["make"]["canonical"]
        or not isinstance(models, list)
        or any(model not in fields["model"]["canonical"] for model in models)
        for make, models in families.items()
    ):
        raise ValueError("model_families must reference canonical make/model values")
    return Dictionaries(
        version,
        digest,
        FuzzyConfig(tuple(names), tuple(float(w) for w in weights), *map(float, bounds)),
        {name: _field(name, fields[name]) for name in FIELDS},
        {make: tuple(models) for make, models in families.items()},
    )


def load_dictionaries(path: Path) -> Dictionaries:
    """Explicit file I/O; importing this module reads nothing."""
    return parse_dictionaries(json.loads(path.read_text(encoding="utf-8")))
