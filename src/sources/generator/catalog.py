"""Committed seed, reserved test block, and named fixtures (`§6.2`, `§6.4`).

These constants are the names later tests assert against. The generator must place
each plate in the cohort the name claims; it must not invent a second copy of any
of them. `AGENTS.md`: assert against `FIXTURE_SCRAPPED_STILL_SIGHTED`, never a count.
"""

from __future__ import annotations

from datetime import date

SEED = 65601
"""One RNG seed, committed. Re-running the generator reproduces the corpus byte for byte."""

ASOF = date(2026, 9, 3)
"""Corpus 'today'. Policy windows and the 60-day sighting span are computed from this."""

SIGHTING_DAYS = 60
THEFT_REPORTS = 20  # D-022: §6.2's 12 unrecovered + 8 recovered, not §6.1's stale 18
SCRAPPAGE_ROWS = 25
MORTH_CASES = 40
RTO_VEHICLES = 500
RTO_OWNERS = 480
DUAL_OWNERS = 20
INSURED_VEHICLES = 430  # 500 - 70 never_insured
NEVER_INSURED = 70
OCR_READS = 35
SIGHTED_NOT_IN_RTO = 25
INSURED_NO_ANPR = 90
CAMERAS = 12
TARGET_POLICIES = 620
TARGET_READS = 4000

RESERVED_STATE = "ZZ"
"""Not a MoRTH-issued state or UT code. Every plate in this corpus starts with it."""

RESERVED_PATTERN = r"^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$"
"""Structurally the §4.6 groups (state, RTO, series, number) drawn from the reserved block."""

# Exclusive standing cohorts of §6.2, sizes as published. Sum 435; 65 further
# vehicles are ordinary_insured so the rto universe is 500.
COHORT_SIZES: dict[str, int] = {
    "clean_insured": 180,
    "expired_lt_30_days": 45,
    "expired_gt_1_year": 60,
    "never_insured": 70,
    "stolen_unrecovered": 12,
    "stolen_recovered": 8,
    "cancelled_only": 15,
    "future_only": 10,
    "scrapped_still_sighted": 15,
    "overlapping_policies": 20,
}

SECTION_6_2_COHORTS: tuple[str, ...] = (
    "clean_insured",
    "expired_lt_30_days",
    "expired_gt_1_year",
    "never_insured",
    "stolen_unrecovered",
    "stolen_recovered",
    "cancelled_only",
    "future_only",
    "scrapped_still_sighted",
    "overlapping_policies",
    "sighted_not_in_rto",
    "ocr_corrupted",
    "owner_with_two_vehicles",
    "insured_no_anpr",
)

HETEROGENEITY_ROWS: tuple[str, ...] = tuple(f"H{i}" for i in range(1, 14))

VERDICTS: tuple[str, ...] = (
    "INSURED",
    "EXPIRED",
    "NOT_COVERED",
    "UNINSURED",
    "STOLEN_OR_SCRAPPED",
    "INSUFFICIENT_EVIDENCE",
)

# Named vehicles. Compact uppercase is the canonical form (D-005).
FIXTURE_CLEAN_INSURED = "ZZ0AAA0001"
FIXTURE_EXPIRED_LT_30 = "ZZ0AAA0002"
FIXTURE_EXPIRED_GT_1Y = "ZZ0AAA0003"
FIXTURE_NEVER_INSURED = "ZZ0AAA0004"
FIXTURE_STOLEN_UNRECOVERED = "ZZ0AAA0005"
FIXTURE_STOLEN_RECOVERED = "ZZ0AAA0006"
FIXTURE_CANCELLED_ONLY = "ZZ0AAA0007"
FIXTURE_FUTURE_ONLY = "ZZ0AAA0008"
FIXTURE_SCRAPPED_STILL_SIGHTED = "ZZ0AAA0009"
FIXTURE_OVERLAPPING_POLICIES = "ZZ0AAA0010"
FIXTURE_OWNER_WITH_TWO_VEHICLES = "ZZ0AAA0012"
FIXTURE_OWNER_WITH_TWO_VEHICLES_B = "ZZ0AAA0013"
FIXTURE_INSURED_NO_ANPR = "ZZ0AAA0014"
FIXTURE_OCR_CORRUPTED = "ZZ0AOI1508"
FIXTURE_INSUFFICIENT_EVIDENCE = "ZZ0AOS5810"
FIXTURE_SIGHTED_NOT_IN_RTO = "ZZ9ZAA0001"

NAMED_STANDING: dict[str, str] = {
    FIXTURE_CLEAN_INSURED: "clean_insured",
    FIXTURE_EXPIRED_LT_30: "expired_lt_30_days",
    FIXTURE_EXPIRED_GT_1Y: "expired_gt_1_year",
    FIXTURE_NEVER_INSURED: "never_insured",
    FIXTURE_STOLEN_UNRECOVERED: "stolen_unrecovered",
    FIXTURE_STOLEN_RECOVERED: "stolen_recovered",
    FIXTURE_CANCELLED_ONLY: "cancelled_only",
    FIXTURE_FUTURE_ONLY: "future_only",
    FIXTURE_SCRAPPED_STILL_SIGHTED: "scrapped_still_sighted",
    FIXTURE_OVERLAPPING_POLICIES: "overlapping_policies",
    FIXTURE_OWNER_WITH_TWO_VEHICLES: "clean_insured",
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B: "clean_insured",
    FIXTURE_INSURED_NO_ANPR: "clean_insured",
    FIXTURE_OCR_CORRUPTED: "clean_insured",
    FIXTURE_INSUFFICIENT_EVIDENCE: "clean_insured",
}

MUST_SIGHT: frozenset[str] = frozenset(
    {
        "stolen_unrecovered",
        "stolen_recovered",
        "scrapped_still_sighted",
    }
)
