"""Case features for one target field, computed only from native records and plate evidence.

Witnesses are the other registry's independently stored value for the same field. An
ANPR observation's witness is the RTO registration nearest to its plate evidence; an RTO
registration's witnesses are the ANPR observations whose nearest registration it is.
The link uses the published OCR-weighted plate scorer alone. Context never chooses a
witness, so a witness cannot be selected because it agrees.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import floor, inf, nextafter

from cleanse.dictionary import Dictionaries, Lookup
from cleanse.menu import Case
from cleanse.proposals import LinkCandidate, PlateInput, PlateLink, WitnessRecord
from common.records import NativeRecord, ProjectionSnapshot
from record_match.blocking import EditIndex
from record_match.bounded import bounded_edit_tenths
from record_match.measures import weighted_levenshtein
from record_match.rank import comparison
from record_match.scoring import Config, Scorer

# Target relations and their field → native attribute names.
TARGETS: dict[tuple[str, str], dict[str, str]] = {
    ("anpr", "observed_vehicle"): {
        "make": "make_seen",
        "model": "model_seen",
        "colour": "colour_seen",
        "body": "body_type",
    },
    ("rto", "registration"): {"make": "make", "model": "model", "colour": "colour"},
}
ORIGINS = {
    "anpr": "ANPR roadside classifier observation (observed_vehicle)",
    "rto": "RTO registration desk record",
}


def text(value: object) -> str | None:
    return None if value is None else str(value)


def key_of(record: NativeRecord) -> dict[str, str | int]:
    return {
        k: v if isinstance(v, int) and not isinstance(v, bool) else str(v)
        for k, v in record.key.items()
    }


@dataclass(frozen=True)
class Witness:
    state: str
    value: str | None = None
    raw: str | None = None
    source: str | None = None
    link: str | None = None
    link_distance: float | None = None
    link_origin: str | None = None
    make: str | None = None
    records: tuple[WitnessRecord, ...] = ()
    explanation: str = ""


# A witness link is stricter than a review candidate (record-matcher max_distance 2.0):
# at most one ordinary edit (or OCR-cheap substitutions totalling 1.0), and every other
# registration at least one further ordinary edit away. Hand-set, published here.
LINK_MAX_DISTANCE = 1.0
LINK_MIN_MARGIN = 1.0


class Linker:
    """One request-local index over current RTO registration plates."""

    def __init__(self, rto: ProjectionSnapshot | None, config: Config) -> None:
        self.available = rto is not None and rto.complete
        self.unavailable_reason = (
            "RTO projection incomplete; cannot choose a unique witness"
            if rto is not None
            else "RTO did not answer"
        )
        self.by_value: dict[str, list[NativeRecord]] = defaultdict(list)
        for row in rto.records if rto else ():
            if row.relation == "registration" and row.values.get("registration_mark"):
                value = comparison(str(row.values["registration_mark"]))
                if value:
                    self.by_value[value].append(row)
        self.values = tuple(sorted(self.by_value))
        # The published scorer configuration supplies the OCR pairs and their cost.
        self.measure_config = Scorer(config, (), ()).measure_config
        self.index = EditIndex(self.values, fold_pairs=self.measure_config.ocr_pairs)
        self.folded: dict[str, list[str]] = defaultdict(list)
        for value in self.values:
            self.folded[self.index.fold(value)].append(value)
        self.pairs = {
            a: b
            for pair in self.measure_config.ocr_pairs
            for a, b in ((pair[0], pair[1]), (pair[1], pair[0]))
        }
        self.cache: dict[tuple[str, float], tuple[tuple[str, float], ...]] = {}

    def distance(self, left: str, right: str, budget: float) -> float | None:
        cheap = self.measure_config.ocr_substitution_cost * 10
        if cheap == round(cheap):
            # Same integer-tenths banded DP the matcher uses for its published 0.3 cost.
            tenths = bounded_edit_tenths(
                left, right, floor(nextafter(budget * 10, inf)), self.pairs, cheap=round(cheap)
            )
            return None if tenths is None else tenths / 10
        value = weighted_levenshtein(left, right, config=self.measure_config).distance
        return None if value is None else float(value)

    def near(self, query: str, budget: float) -> tuple[tuple[str, float], ...]:
        """Every registration within budget: lossless index filter + exact weighted DP."""
        key = (query, budget)
        if key not in self.cache:
            if budget < 1:
                # Insertions, deletions and other substitutions cost 1, so below 1 only
                # OCR-pair substitutions fit: rivals share the folded spelling exactly.
                pool: list[str] = self.folded.get(self.index.fold(query), [])
            else:
                pool = [self.values[i] for i in self.index.candidates(query, budget).ids]
            found = []
            for other in pool:
                distance = self.distance(query, other, budget)
                if distance is not None and distance <= budget:
                    found.append((other, distance))
            self.cache[key] = tuple(sorted(found, key=lambda x: (x[1], x[0])))
        return self.cache[key]

    def link(self, inputs: tuple[PlateInput, ...]) -> tuple[PlateLink, NativeRecord | None]:
        if not self.available:
            return PlateLink(state="unavailable", explanation=self.unavailable_reason), None
        usable = [(i, comparison(i.text)) for i in inputs if comparison(i.text)]
        if not usable:
            return PlateLink(state="no_plate", explanation="No plate evidence to link"), None
        found = [(0.0, query, item) for item, query in usable if query in self.by_value] or [
            (distance, value, item)
            for item, query in usable
            for value, distance in self.near(query, LINK_MAX_DISTANCE)
        ]
        if not found:
            return (
                PlateLink(
                    state="no_link",
                    explanation=f"No RTO registration within witness plate distance "
                    f"{LINK_MAX_DISTANCE:g}",
                ),
                None,
            )
        best, value, item = min(found, key=lambda x: (x[0], x[1], x[2].origin))
        # Any other registration closer than best + margin, for ANY plate input, competes.
        budget = nextafter(best + LINK_MIN_MARGIN, -inf)
        probe = sorted(
            {
                (distance, other, entry.text, entry.origin)
                for entry, query in usable
                for other, distance in self.near(query, budget)
            }
        )
        rivals = sorted({d for d, other, _, _ in probe if other != value})
        shown = tuple(
            LinkCandidate(
                registration_mark=str(row.values["registration_mark"]),
                comparison=other,
                distance=distance,
                input_text=text_,
                input_origin=origin,
            )
            for distance, other, text_, origin in probe[:8]
            for row in self.by_value[other][:2]
        )
        rows = self.by_value[value]
        if rivals or len(rows) > 1:
            return (
                PlateLink(
                    state="ambiguous_link",
                    distance=best,
                    runner_up=rivals[0] if rivals else best,
                    input=item,
                    candidates=shown,
                    explanation=(
                        f"Nearest RTO plate at distance {best:g} has a rival at "
                        f"{(rivals[0] if rivals else best):g}; a witness needs a margin of "
                        f"{LINK_MIN_MARGIN:g}"
                    ),
                ),
                None,
            )
        return (
            PlateLink(
                state="linked",
                distance=best,
                input=item,
                candidates=shown,
                explanation=(
                    f"Nearest RTO registration {rows[0].values['registration_mark']} at plate "
                    f"distance {best:g} ({item.origin} plate {item.text}); no other within "
                    f"{best + LINK_MIN_MARGIN:g}"
                ),
            ),
            rows[0],
        )


@dataclass
class LookupCache:
    dictionaries: Dictionaries
    held: dict[tuple[str, str | None, str | None], Lookup] = field(default_factory=dict)

    def __call__(self, field_name: str, raw: str | None, context_make: str | None = None) -> Lookup:
        key = (field_name, raw, context_make)
        if key not in self.held:
            self.held[key] = self.dictionaries.lookup(field_name, raw, context_make=context_make)
        return self.held[key]


def usable(lookup: Lookup) -> str | None:
    """Only an exact dictionary phrase cover lets a witness speak for a field."""
    return lookup.candidate if lookup.state in ("canonical", "alias") else None


def witness_from(
    records: list[tuple[NativeRecord, str, PlateLink]],
    field_name: str,
    source: str,
    lookups: LookupCache,
) -> Witness:
    """records: (witness row, its attribute for this field, the plate link that joined it)."""
    if not records:
        return Witness(state="no_link", source=source, explanation="No linked witness record")
    held: list[WitnessRecord] = []
    makes: set[str] = set()
    for row, attribute, link in records:
        raw = text(row.values.get(attribute))
        lookup = lookups(field_name, raw)
        make_attr = TARGETS[(row.source_id, row.relation)]["make"]
        make = usable(lookups("make", text(row.values.get(make_attr))))
        if make:
            makes.add(make)
        held.append(
            WitnessRecord(
                source=row.source_id,
                relation=row.relation,
                key=key_of(row),
                attribute=attribute,
                raw=raw,
                canonical=usable(lookup),
                lookup_state=lookup.state,
                content_hash=row.content_hash,
                link="exact" if link.distance == 0 else "approximate",
                link_distance=float(link.distance or 0.0),
                link_origin=link.input.origin if link.input else "recorded",
                link_input=link.input.text if link.input else "",
            )
        )
    values = sorted({w.canonical for w in held if w.canonical})
    raws = " | ".join(sorted({w.raw for w in held if w.raw}))
    first = held[0]
    base = Witness(
        state="unusable",
        raw=raws or None,
        source=source,
        link="exact" if all(w.link == "exact" for w in held) else "approximate",
        link_distance=max(w.link_distance for w in held),
        link_origin=first.link_origin,
        make=next(iter(makes)) if len(makes) == 1 else None,
        records=tuple(held),
        explanation=f"Linked {source.upper()} value {raws} is not a dictionary {field_name}",
    )
    if len(values) == 1:
        return replace(
            base,
            state="linked",
            value=values[0],
            explanation=f"{source.upper()} {first.attribute} reads {values[0]}",
        )
    if len(values) > 1:
        return replace(
            base, state="conflict", explanation=f"Witnesses disagree: {', '.join(values)}"
        )
    if all(w.raw is None for w in held):
        return replace(
            base,
            state="missing",
            explanation=f"Linked {source.upper()} record holds no {field_name}",
        )
    return base


def build_case(
    *,
    field_name: str,
    source: str,
    relation: str,
    lookup: Lookup,
    context_make: str | None,
    witness: Witness,
) -> Case:
    return {
        "image.state": None,
        "image.value": None,
        "context.agreement": None,
        "field": field_name,
        "source": source,
        "relation": relation,
        "value.raw": lookup.raw,
        "value.normalized": lookup.normalized,
        "value.tokens": " ".join(lookup.tokens) or None,
        "lookup.state": lookup.state,
        "lookup.candidate": lookup.candidate,
        "lookup.matched": lookup.matched,
        "lookup.residue": " ".join(lookup.residue) or None,
        "lookup.alternatives": "|".join(lookup.alternatives) or None,
        "lookup.safe_typo": "yes" if lookup.safe_typo else "no",
        "lookup.plausible": "yes" if lookup.plausible else "no",
        "lookup.family": lookup.family_state,
        "lookup.parsed_make": lookup.parsed_make,
        "lookup.score": round(lookup.score, 6) if lookup.score is not None else None,
        "context.make": context_make,
        "witness.state": witness.state,
        "witness.value": witness.value,
        "witness.raw": witness.raw,
        "witness.source": witness.source,
        "witness.link": witness.link,
        "witness.link_distance": witness.link_distance,
        "witness.link_origin": witness.link_origin,
        "witness.make": witness.make,
    }
