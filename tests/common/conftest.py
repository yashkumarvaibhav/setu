"""The five `§4` sources, expressed as descriptors.

SETU-0002's acceptance asks that :class:`~common.descriptor.SourceDescriptor` be able to say
everything the five real sources need to say — including `morth`'s nested documents flattened
into relations (`H8`). Fixtures are the honest way to assert that: if the contract cannot
express a source, building it here fails.

These are **not** the sources' real descriptors. Each wrapper serves its own, computed
against its live schema (`SETU-0013`..`SETU-0018`); a descriptor pinned in a test file and
copied into a wrapper would be a second copy that drifts, and `§16.3` exists precisely
because schemas drift. What these fixtures pin is the *shape*.
"""

from __future__ import annotations

import pytest

from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)

TEXT = AttributeType.STRING
INT = AttributeType.INTEGER
NUM = AttributeType.FLOAT


def attr(
    name: str,
    declared_type: AttributeType = TEXT,
    *,
    nullable: bool = True,
    key: bool = False,
    references: tuple[str, str] | None = None,
    date_format: DateFormat | None = None,
    document_path: str | None = None,
    description: str | None = None,
) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name,
        declared_type=declared_type,
        nullable=nullable,
        is_key=key,
        is_foreign_key=references is not None,
        references=(
            None
            if references is None
            else AttributeReference(relation=references[0], attribute=references[1])
        ),
        date_format=date_format,
        document_path=document_path,
        description=description,
    )


# ── §4.1 anpr — Roadside Capture Network ────────────────────────────────────────────────
# Holds no authoritative identity: a string of characters and a confidence, nothing more.
# That is why it does not serve /candidates — it has no identity column to block on.

ANPR = SourceDescriptor(
    source_id="anpr",
    authority="State Traffic Police",
    engine=StorageEngine.SQLITE,
    wire_format=WireFormat.JSON,
    schema_version="1.0.0",
    serves_candidates=False,
    shared_key=SharedKeyDescriptor(
        attribute="plate_text",
        plate_format=PlateFormat.SPACED_UPPER,
        relations=("plate_reads",),
    ),
    relations=(
        RelationDescriptor(
            name="plate_reads",
            primary_key=("read_id",),
            attributes=(
                attr("read_id", INT, nullable=False, key=True),
                attr("plate_text", nullable=False),
                attr("ocr_confidence", NUM, nullable=False),
                attr("camera_id", nullable=False, references=("cameras", "camera_id")),
                attr(
                    "captured_at",
                    nullable=False,
                    date_format=DateFormat.ISO_TIMESTAMP_UTC,
                ),
                attr("lane_no", INT),
                attr("speed_kmph", NUM),
                attr("image_ref"),
            ),
        ),
        RelationDescriptor(
            name="cameras",
            primary_key=("camera_id",),
            attributes=(
                attr("camera_id", nullable=False, key=True),
                attr("location_name"),
                attr("latitude", NUM),
                attr("longitude", NUM),
                attr("highway_code"),
                attr("jurisdiction"),
            ),
        ),
        RelationDescriptor(
            name="observed_vehicle",
            primary_key=("read_id",),
            attributes=(
                attr(
                    "read_id",
                    INT,
                    nullable=False,
                    key=True,
                    references=("plate_reads", "read_id"),
                ),
                attr("body_type"),
                attr("colour_seen"),
                attr("axle_count", INT),
            ),
        ),
    ),
)


# ── §4.2 insurance — Insurance Information Bureau ───────────────────────────────────────
# start_dt and end_dt are VARCHAR(10) on purpose, not DATE columns: H3 needs a source that
# spells a date DD-MM-YYYY in text, and §11.2 must read the format from here rather than
# guess between 03-09-2026 and 09-03-2026.

INSURANCE = SourceDescriptor(
    source_id="insurance",
    authority="Insurance Information Bureau (IIB consortium)",
    engine=StorageEngine.MARIADB,
    wire_format=WireFormat.XML,
    schema_version="1.0.0",
    serves_candidates=False,
    shared_key=SharedKeyDescriptor(
        attribute="vehicle_regn",
        plate_format=PlateFormat.COMPACT_UPPER,
        relations=("policy",),
    ),
    relations=(
        RelationDescriptor(
            name="policy",
            primary_key=("policy_no",),
            attributes=(
                attr("policy_no", nullable=False, key=True),
                attr("vehicle_regn", nullable=False),
                attr("insurer_code", nullable=False, references=("insurer", "insurer_code")),
                attr("cover_type"),
                attr("start_dt", nullable=False, date_format=DateFormat.DMY_DASH),
                attr("end_dt", nullable=False, date_format=DateFormat.DMY_DASH),
                attr("premium_inr", AttributeType.DECIMAL),
                attr("pol_status", description="A active | L lapsed | C cancelled | X expired"),
            ),
        ),
        RelationDescriptor(
            name="insurer",
            primary_key=("insurer_code",),
            attributes=(
                attr("insurer_code", nullable=False, key=True),
                attr("insurer_name"),
                attr("irdai_licence"),
            ),
        ),
        RelationDescriptor(
            name="claim",
            primary_key=("claim_id",),
            attributes=(
                attr("claim_id", nullable=False, key=True),
                attr("policy_no", nullable=False, references=("policy", "policy_no")),
                attr("claim_dt", date_format=DateFormat.DMY_DASH),
                attr("claim_amount_inr", AttributeType.DECIMAL),
                attr("claim_status"),
            ),
        ),
    ),
)


# ── §4.3 rto — Regional Transport Office registry ───────────────────────────────────────
# The identity anchor: the only source that can say what the vehicle *is*, and so the only
# one that serves /candidates for §12.1 stage 1. registered_on is a real DATE, unlike §4.2 —
# the heterogeneity is designed in one row at a time (§5).

RTO = SourceDescriptor(
    source_id="rto",
    authority="Department of Transport",
    engine=StorageEngine.POSTGRESQL,
    wire_format=WireFormat.JSON,
    schema_version="1.0.0",
    serves_candidates=True,
    shared_key=SharedKeyDescriptor(
        attribute="registration_mark",
        plate_format=PlateFormat.HYPHENATED_UPPER,
        relations=("registration", "fitness", "hypothecation"),
    ),
    relations=(
        RelationDescriptor(
            name="registration",
            primary_key=("registration_mark",),
            attributes=(
                attr("registration_mark", nullable=False, key=True),
                attr("chassis_no", nullable=False),
                attr("engine_no", nullable=False),
                attr("owner_id", INT, nullable=False, references=("owner", "owner_id")),
                attr("make"),
                attr("model"),
                attr("variant"),
                attr("fuel"),
                attr("vehicle_class"),
                attr("registered_on", AttributeType.DATE, nullable=False,
                     date_format=DateFormat.ISO_DATE),
                attr("rto_code"),
            ),
        ),
        RelationDescriptor(
            name="owner",
            primary_key=("owner_id",),
            attributes=(
                attr("owner_id", INT, nullable=False, key=True),
                # H4: ONE column here, two in morth. §9 resolves the granularity conflict.
                attr("owner_full_name", nullable=False),
                attr("father_name"),
                attr("address_line"),
                attr("city"),
                attr("state"),
                attr("pincode"),
                attr("mobile"),
            ),
        ),
        RelationDescriptor(
            name="fitness",
            primary_key=("registration_mark",),
            attributes=(
                attr("registration_mark", nullable=False, key=True,
                     references=("registration", "registration_mark")),
                attr("fitness_valid_upto", AttributeType.DATE, date_format=DateFormat.ISO_DATE),
                attr("puc_valid_upto", AttributeType.DATE, date_format=DateFormat.ISO_DATE),
            ),
        ),
        RelationDescriptor(
            name="hypothecation",
            primary_key=("registration_mark",),
            attributes=(
                attr("registration_mark", nullable=False, key=True,
                     references=("registration", "registration_mark")),
                attr("financier_name"),
                attr("hp_active", AttributeType.BOOLEAN),
            ),
        ),
    ),
)


# ── §4.4 theft — Crime Records & Scrappage registry ─────────────────────────────────────
# Emits CSV with a header row and no types, so everything arrives as text (H9). The declared
# types below are still the real ones: §11.4 coerces against the descriptor, which is only
# possible because the descriptor tells the truth about the column rather than about the wire.

THEFT = SourceDescriptor(
    source_id="theft",
    authority="National Crime Records Bureau / Authorised Scrapping Facilities",
    engine=StorageEngine.SQLITE,
    wire_format=WireFormat.CSV,
    schema_version="1.0.0",
    serves_candidates=False,
    shared_key=SharedKeyDescriptor(
        attribute="veh_reg_num",
        plate_format=PlateFormat.COMPACT_LOWER,
        relations=("theft_report", "scrappage"),
    ),
    relations=(
        RelationDescriptor(
            name="theft_report",
            primary_key=("fir_no",),
            attributes=(
                attr("fir_no", nullable=False, key=True),
                attr("veh_reg_num", nullable=False),
                attr("reported_on", nullable=False, date_format=DateFormat.YMD_SLASH),
                attr("police_station"),
                attr("district"),
                # H13: one of three columns called "status" across the five sources, none of
                # them equivalent. §8's review gate has to be shown rejecting these.
                attr("recovery_status",
                     description="NOT_RECOVERED | RECOVERED | PARTIAL"),
            ),
        ),
        RelationDescriptor(
            name="scrappage",
            primary_key=("cert_no",),
            attributes=(
                attr("cert_no", nullable=False, key=True),
                attr("veh_reg_num", nullable=False),
                attr("scrapped_on", nullable=False, date_format=DateFormat.YMD_SLASH),
                attr("facility_code"),
                attr("facility_name"),
                attr("hulk_weight_kg", NUM),
            ),
        ),
    ),
)


# ── §4.5 morth — Ministry enforcement register ──────────────────────────────────────────
# H8: a filesystem JSON document store, flattened by its wrapper into relations so that one
# bounded query surface (§10.4) covers all five sources. `evidence_bundle` is deliberately
# not projected: §4.5 leaves its shape open, and an attribute with no declared shape is one
# the planner could push a predicate at and get anything back.

MORTH = SourceDescriptor(
    source_id="morth",
    authority="Ministry of Road Transport & Highways",
    engine=StorageEngine.FILESYSTEM_JSON,
    wire_format=WireFormat.JSON,
    schema_version="1.0.0",
    serves_candidates=False,
    shared_key=SharedKeyDescriptor(
        attribute="vehicle_id",
        plate_format=PlateFormat.COMPACT_UPPER,
        relations=("enforcement_case", "challan"),
    ),
    relations=(
        RelationDescriptor(
            name="enforcement_case",
            primary_key=("case_ref",),
            document_path="enforcement_case",
            attributes=(
                attr("case_ref", nullable=False, key=True, document_path="case_ref"),
                attr("vehicle_id", nullable=False, document_path="vehicle_id"),
                attr("opened_on", nullable=False, date_format=DateFormat.DMY_SLASH,
                     document_path="opened_on"),
                attr("category", document_path="category"),
                attr("severity", document_path="severity"),
                attr("status", document_path="status",
                     description="OPEN | UNDER_REVIEW | CLOSED — not theft's status (H13)"),
                # H4: two columns here against rto.owner_full_name's one.
                attr("reported_by_first_name", document_path="reported_by.first_name"),
                attr("reported_by_last_name", document_path="reported_by.last_name"),
            ),
        ),
        RelationDescriptor(
            name="challan",
            primary_key=("challan_no",),
            document_path="challan",
            attributes=(
                attr("challan_no", nullable=False, key=True, document_path="challan_no"),
                attr("vehicle_id", nullable=False, document_path="vehicle_id"),
                attr("issued_on", nullable=False, date_format=DateFormat.DMY_SLASH,
                     document_path="issued_on"),
                attr("section", document_path="section"),
                attr("amount_inr", INT, document_path="amount_inr"),
                attr("paid", AttributeType.BOOLEAN, document_path="paid"),
            ),
        ),
    ),
)


ALL_FIVE: tuple[SourceDescriptor, ...] = (ANPR, INSURANCE, RTO, THEFT, MORTH)


@pytest.fixture
def five_sources() -> tuple[SourceDescriptor, ...]:
    return ALL_FIVE
