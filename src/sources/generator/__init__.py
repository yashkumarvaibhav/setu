"""Synthetic corpus generator (`SETU-0005`, `§6`).

One seeded function produces five isolated per-source datasets and a fixture
manifest. It does not open a database and it does not import the five source
packages — loaders in SETU-0006..0010 read the files this package writes.
"""

from __future__ import annotations

from .build import emit_corpus, emit_documents, generate_corpus, scale_line
from .catalog import (
    ASOF,
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_GT_1Y,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_FUTURE_ONLY,
    FIXTURE_INSUFFICIENT_EVIDENCE,
    FIXTURE_INSURED_NO_ANPR,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_OVERLAPPING_POLICIES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_SIGHTED_NOT_IN_RTO,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    HETEROGENEITY_ROWS,
    SECTION_6_2_COHORTS,
    SEED,
    VERDICTS,
)
from .plates import Plate

__all__ = [
    "ASOF",
    "FIXTURE_CANCELLED_ONLY",
    "FIXTURE_CLEAN_INSURED",
    "FIXTURE_EXPIRED_GT_1Y",
    "FIXTURE_EXPIRED_LT_30",
    "FIXTURE_FUTURE_ONLY",
    "FIXTURE_INSUFFICIENT_EVIDENCE",
    "FIXTURE_INSURED_NO_ANPR",
    "FIXTURE_NEVER_INSURED",
    "FIXTURE_OCR_CORRUPTED",
    "FIXTURE_OVERLAPPING_POLICIES",
    "FIXTURE_OWNER_WITH_TWO_VEHICLES",
    "FIXTURE_OWNER_WITH_TWO_VEHICLES_B",
    "FIXTURE_SCRAPPED_STILL_SIGHTED",
    "FIXTURE_SIGHTED_NOT_IN_RTO",
    "FIXTURE_STOLEN_RECOVERED",
    "FIXTURE_STOLEN_UNRECOVERED",
    "HETEROGENEITY_ROWS",
    "SECTION_6_2_COHORTS",
    "SEED",
    "VERDICTS",
    "Plate",
    "emit_corpus",
    "emit_documents",
    "generate_corpus",
    "scale_line",
]
