"""Matcher inputs assembled without talking to a wrapper process (`SETU-0024`).

Descriptors are the in-process constants each wrapper already publishes — the
same objects `/descriptor` would return. Profiles are computed from the seeded
generator, which is the corpus the five stores hold. That is what lets the
report and the tests measure one number, and what lets `python -m src.match.report`
run without the seven services being up.

The combiner itself never imports this module. It takes descriptors and profiles
as arguments, so a snapshot (`§8.1`) can feed it later without this offline path
becoming a back door into a store.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Final

from common.context import core_view
from common.descriptor import SourceDescriptor
from common.profile import AttributeProfile
from sources.generator.build import generate_corpus
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.profiling import profile_attribute
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

# The matcher sees each source's Part A relations only (`common.context.core_view`): Part C's
# extension relations are reached by foreign-key traversal, not by schema matching.
FIVE_DESCRIPTORS: Final[tuple[SourceDescriptor, ...]] = tuple(
    core_view(descriptor) for descriptor in (ANPR, INSURANCE, RTO, THEFT, MORTH)
)

# Corpus field name per (source, relation). `morth` is nested (`H8`) and is flattened
# here the way its wrapper flattens it, so the profiled shape matches the descriptor.
LAYOUT: Final[Mapping[str, Mapping[str, str]]] = {
    "anpr": {
        "cameras": "cameras",
        "plate_reads": "plate_reads",
        "observed_vehicle": "observed_vehicle",
    },
    "insurance": {"insurer": "insurers", "policy": "policies", "claim": "claims"},
    "rto": {
        "owner": "owners",
        "registration": "registrations",
        "fitness": "fitness",
        "hypothecation": "hypothecation",
    },
    "theft": {"theft_report": "theft_reports", "scrappage": "scrappage"},
    "morth": {"enforcement_case": "enforcement_cases", "challan": "challans"},
}


def _flatten(row: Mapping[str, object]) -> dict[str, object]:
    flat: dict[str, object] = {}
    for key, value in row.items():
        if isinstance(value, dict):
            flat.update({f"{key}_{inner}": v for inner, v in value.items()})
        elif not isinstance(value, list):
            flat[key] = value
    return flat


@lru_cache(maxsize=1)
def offline_profiles() -> Mapping[tuple[str, str, str], AttributeProfile]:
    """Every column of all five sources, profiled from the seeded corpus."""
    corpus = generate_corpus()
    built: dict[tuple[str, str, str], AttributeProfile] = {}
    for source, relations in LAYOUT.items():
        for relation, field in relations.items():
            rows = [_flatten(row) for row in getattr(corpus, field)]
            columns = sorted({key for row in rows for key in row})
            for column in columns:
                values = [row.get(column) for row in rows]
                built[(source, relation, column)] = profile_attribute(
                    relation, column, values  # type: ignore[arg-type]
                )
    return built
