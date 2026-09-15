"""The `§7` mediated schema, expressed as a descriptor (`SETU-0020`, `D-010`, `§8.1`).

The matcher's **target** side. Without this it can only relate sources to each other, and
`§9`'s mapping rules are `source → global`: knowing that `plate_text` resembles
`vehicle_regn` does not tell a compiler that either feeds `Vehicle.vrn`. That gap was a
real hole in the middle of rubric item 5, found by an external audit and closed by
`D-010`; this module is the closing.

It is deliberately the **same shape** as a source descriptor. The matcher then has one
kind of input on both sides, `Ssim` traverses the global schema's relation tree exactly as
it traverses a source's, and nothing in the matcher needs a special case for "the target".

Two things it is not.

It is **not a source**. It has no wrapper, no port, no store, and `serves_candidates` is
false. `source_id` is `global` because the descriptor requires one; a test asserts that
`global` is not in the mediator's registered sources, so nothing can dispatch a query to
it by accident.

It has **no verdict column**, and that omission is `§7`'s. A verdict is a computation over
these relations, never a stored one — it is only ever as fresh as the query that produced
it, and a stored one would go stale silently.
"""

from __future__ import annotations

from typing import Final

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

GLOBAL_ID: Final[str] = "global"
GLOBAL_VERSION: Final[str] = "global-1"
VRN: Final[str] = "vrn"

TEXT = AttributeType.STRING
INT = AttributeType.INTEGER
DEC = AttributeType.DECIMAL
FLOAT = AttributeType.FLOAT
BOOL = AttributeType.BOOLEAN
DATE = AttributeType.DATE
TS = AttributeType.TIMESTAMP


def _attr(
    name: str,
    declared: AttributeType,
    *,
    nullable: bool = True,
    key: bool = False,
    references: tuple[str, str] | None = None,
    date_format: DateFormat | None = None,
    description: str | None = None,
) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name,
        declared_type=declared,
        nullable=nullable,
        is_key=key,
        is_foreign_key=references is not None,
        references=(
            None
            if references is None
            else AttributeReference(relation=references[0], attribute=references[1])
        ),
        date_format=date_format,
        description=description,
    )


def _vrn(*, key: bool = True) -> AttributeDescriptor:
    """`vrn` on every relation — the canonical registration number (`§7`, `D-005`).

    "It exists in no source in that exact role; it is produced by `§11`." So the global
    schema declares the form the system normalizes *to*, and every source's own spelling
    is a correspondence into it rather than a copy of it.
    """
    return _attr(
        VRN,
        TEXT,
        nullable=False,
        key=key,
        description="Canonical registration number: uppercase, separators stripped "
        "(§7, D-005). Exists in no source in this exact role — §11 produces it, and "
        "every source's own spelling is a correspondence into it.",
    )


MEDIATED_SCHEMA: Final[SourceDescriptor] = SourceDescriptor(
    source_id=GLOBAL_ID,
    authority="Setu mediated schema (§7)",
    # Nothing stores this. The descriptor shape requires an engine, and saying so
    # plainly is better than picking one that implies a store exists.
    engine=StorageEngine.FILESYSTEM_JSON,
    wire_format=WireFormat.JSON,
    schema_version=GLOBAL_VERSION,
    serves_candidates=False,
    relations=(
        RelationDescriptor(
            name="Vehicle",
            primary_key=(VRN,),
            description="What the vehicle is. Fed chiefly by rto, the identity anchor.",
            attributes=(
                _vrn(),
                _attr("make", TEXT),
                _attr("model", TEXT),
                _attr("variant", TEXT),
                _attr("fuel", TEXT),
                _attr("vehicle_class", TEXT),
                _attr("chassis_no", TEXT),
                _attr("engine_no", TEXT),
                _attr("registered_on", DATE, date_format=DateFormat.ISO_DATE),
                _attr("rto_code", TEXT),
            ),
        ),
        RelationDescriptor(
            name="Owner",
            primary_key=(VRN,),
            description="Who holds it. `owner_name` is ONE attribute — morth's two name "
            "fields are a granularity conflict (H4) resolved by a derived mapping (§9.7).",
            attributes=(
                _vrn(),
                _attr(
                    "owner_name",
                    TEXT,
                    description="One name. rto stores one column and morth stores two "
                    "(H4); the global schema takes the coarser granularity because "
                    "splitting a name is lossy in a way joining one is not.",
                ),
                _attr("father_name", TEXT),
                _attr("address", TEXT),
                _attr("city", TEXT),
                _attr("state", TEXT),
                _attr("pincode", TEXT),
                _attr("mobile", TEXT),
            ),
        ),
        RelationDescriptor(
            name="InsuranceCover",
            primary_key=("policy_no",),
            description="One row PER POLICY, not per vehicle (§7). Collapsing to one row "
            "per vehicle would hide the overlapping-policy conflict (§13) before anyone "
            "could see it.",
            attributes=(
                _vrn(key=False),
                _attr("policy_no", TEXT, nullable=False, key=True),
                _attr("insurer_name", TEXT),
                _attr("cover_type", TEXT),
                _attr(
                    "valid_from",
                    DATE,
                    date_format=DateFormat.ISO_DATE,
                    description="A real DATE here. insurance stores DD-MM-YYYY text "
                    "(H3); §11.2 parses against the format the descriptor declares.",
                ),
                _attr("valid_to", DATE, date_format=DateFormat.ISO_DATE),
                _attr(
                    "cover_status",
                    TEXT,
                    description="A word, where insurance stores a single opaque letter "
                    "(H6). §11.3 maps the vocabulary with a recorded rule.",
                ),
            ),
        ),
        RelationDescriptor(
            name="Sighting",
            primary_key=("read_id",),
            description="Where it has been seen. Fed by anpr alone.",
            attributes=(
                _vrn(key=False),
                _attr("read_id", INT, nullable=False, key=True),
                _attr("seen_at", TS, date_format=DateFormat.ISO_TIMESTAMP_UTC),
                _attr("location", TEXT),
                _attr("camera_id", TEXT),
                _attr("confidence", FLOAT),
                _attr("speed_kmph", FLOAT),
                _attr("body_type_seen", TEXT),
            ),
        ),
        RelationDescriptor(
            name="Legal",
            primary_key=(VRN,),
            description="Fitness, pollution and finance. puc and hp are acronyms the §8 "
            "thesaurus expands before any name match works (H5).",
            attributes=(
                _vrn(),
                _attr("fitness_valid_upto", DATE, date_format=DateFormat.ISO_DATE),
                _attr("puc_valid_upto", DATE, date_format=DateFormat.ISO_DATE),
                _attr("hp_active", BOOL),
                _attr("financier", TEXT),
            ),
        ),
        RelationDescriptor(
            name="Adverse",
            primary_key=("reference",),
            description="Theft and scrappage unioned under one `kind` (§7), because §14 "
            "treats them identically and no consumer needs them apart.",
            attributes=(
                _vrn(key=False),
                _attr("reference", TEXT, nullable=False, key=True),
                _attr(
                    "kind",
                    TEXT,
                    description="THEFT | SCRAPPAGE. One of three attributes across this "
                    "system that a name matcher will want to call 'status' (H13).",
                ),
                _attr("occurred_on", DATE, date_format=DateFormat.ISO_DATE),
                _attr("detail", TEXT),
                _attr(
                    "resolution",
                    TEXT,
                    description="OPEN | RECOVERED | CLOSED; scrappage is always OPEN. "
                    "theft.recovery_status feeds this — and morth.status and "
                    "insurance.pol_status must NOT (H13, §8.2's constraint gate).",
                ),
            ),
        ),
        RelationDescriptor(
            name="Enforcement",
            primary_key=("case_ref",),
            description="What the Ministry has on file. The only relation Setu writes "
            "back to (§17.3).",
            attributes=(
                _vrn(key=False),
                _attr("case_ref", TEXT, nullable=False, key=True),
                _attr("opened_on", DATE, date_format=DateFormat.ISO_DATE),
                _attr("category", TEXT),
                _attr("severity", TEXT),
                _attr("case_status", TEXT),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute=VRN,
        plate_format=PlateFormat.COMPACT_UPPER,
        relations=(
            "Vehicle",
            "Owner",
            "InsuranceCover",
            "Sighting",
            "Legal",
            "Adverse",
            "Enforcement",
        ),
    ),
)

GLOBAL_RELATIONS: Final[tuple[str, ...]] = tuple(
    relation.name for relation in MEDIATED_SCHEMA.relations
)
"""The seven `§7` relation names, in schema order. The global query names these, never sources."""

GLOBAL_ATTRIBUTES: Final[tuple[tuple[str, str], ...]] = tuple(
    (relation.name, attribute.name)
    for relation in MEDIATED_SCHEMA.relations
    for attribute in relation.attributes
)
"""Every `(relation, attribute)` in the mediated schema — the matcher's target space."""

GLOBAL_ATTRIBUTE_INDEX: Final[dict[str, frozenset[str]]] = {
    relation.name: frozenset(attribute.name for attribute in relation.attributes)
    for relation in MEDIATED_SCHEMA.relations
}
"""Lookup used by `§10.1` parse to reject an unknown name rather than drop it."""

STRUCTURAL_ATTRIBUTES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("Adverse", "kind"),
    }
)
"""`(relation, attribute)` pairs no correspondence can ever supply.

`Adverse.kind` is a constant chosen by the branch a row arrived on — `THEFT` from
`theft.theft_report`, `SCRAPPAGE` from `theft.scrappage` (`MR-057`, `MR-062`) — so its
GAV rules carry no source attribute and no pairing key at all. The compile gate already
exempts them (`requires_accepted=False`, `§9.7`); `completeness()` must exempt them too,
or the review screen reports a gap no reviewer action can close.

`tests/mapping/test_compile.py` recomputes this set from `GAV_VIEWS` so it cannot drift
away from the rules it describes. It is declared here, not imported from `mapping`,
because `mapping` imports `match` and the dependency may not run both ways.
"""
