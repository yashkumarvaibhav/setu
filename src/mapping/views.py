"""The seven `§7` GAV views (`SETU-0026`, `§9.4`-`§9.8`, `C§5.1`, `F30`).

This is Clio's *operational* mapping (`C§6`): it relates source instances to global
instances. Correspondences (`SETU-0025`) are the uninterpreted pairings it binds as
provenance. The compiler turns each view into a plan of wrapper requests plus local
transforms; the SQL below is explanatory and is never executed (`D-011`, `§9.3.1`).

Rule ids already cited by `§16.3` tests are kept: `MR-001` (anpr plate), `MR-004`
(rto make), `MR-011` (pol_status), `MR-012` (end_dt), `MR-030` (recovery_status).
"""

from __future__ import annotations

from typing import Final

from common.vocabulary import DateFormat
from mapping.rules import FetchSpec, GlobalView, JoinStep, MappingRule
from mapping.transforms import (
    Concat,
    Constant,
    CoverStatus,
    Identity,
    Normalize,
    Transform,
    compose,
)

CANON = Normalize("canon_vrn")
# The theft vrn chain: CSV text → typed string → canonical vrn (`§9.3` composition).
THEFT_VRN = compose(CANON, Identity())
THEFT_DATE = Normalize("to_date", date_format=DateFormat.YMD_SLASH)
INS_DATE = Normalize("to_date", date_format=DateFormat.DMY_DASH)
MORTH_DATE = Normalize("to_date", date_format=DateFormat.DMY_SLASH)
ID = Identity()


def _r(
    rule_id: str,
    target_relation: str,
    target_attribute: str,
    source: str,
    source_relation: str,
    source_attribute: str,
    transform: Transform,
    *,
    join_path: tuple[JoinStep, ...] = (),
    extras: tuple[str, ...] = (),
    branch: str | None = None,
    requires_accepted: bool = True,
) -> MappingRule:
    return MappingRule(
        rule_id=rule_id,
        target_relation=target_relation,
        target_attribute=target_attribute,
        source=source,
        source_relation=source_relation,
        source_attribute=source_attribute,
        transform=transform,
        join_path=join_path,
        extras=extras,
        branch=branch,
        requires_accepted=requires_accepted,
    )


def _const(
    rule_id: str,
    target_relation: str,
    target_attribute: str,
    value: str,
    *,
    source: str,
    source_relation: str,
    branch: str,
) -> MappingRule:
    return MappingRule(
        rule_id=rule_id,
        target_relation=target_relation,
        target_attribute=target_attribute,
        source=source,
        source_relation=source_relation,
        source_attribute=None,
        transform=Constant(value),
        branch=branch,
        requires_accepted=False,
    )


# ── Vehicle (`§9.4`) ───────────────────────────────────────────────────────────

VEHICLE_SQL = """\
Vehicle := SELECT canon_vrn(r.registration_mark) AS vrn,
                  r.make, r.model, r.variant, r.fuel, r.vehicle_class,
                  r.chassis_no, r.engine_no, r.registered_on, r.rto_code
           FROM   rto.registration r;\
"""

VEHICLE = GlobalView(
    relation="Vehicle",
    fetches=(
        FetchSpec(
            source_id="rto",
            relation="registration",
            alias="r",
            key_predicate="registration_mark = <inverted vrn>",
        ),
    ),
    rules=(
        _r("MR-005", "Vehicle", "vrn", "rto", "registration", "registration_mark", CANON),
        _r("MR-004", "Vehicle", "make", "rto", "registration", "make", ID),
        _r("MR-006", "Vehicle", "model", "rto", "registration", "model", ID),
        _r("MR-007", "Vehicle", "variant", "rto", "registration", "variant", ID),
        _r("MR-008", "Vehicle", "fuel", "rto", "registration", "fuel", ID),
        _r("MR-009", "Vehicle", "vehicle_class", "rto", "registration", "vehicle_class", ID),
        _r("MR-010", "Vehicle", "chassis_no", "rto", "registration", "chassis_no", ID),
        _r("MR-031", "Vehicle", "engine_no", "rto", "registration", "engine_no", ID),
        _r("MR-032", "Vehicle", "registered_on", "rto", "registration", "registered_on", ID),
        _r("MR-033", "Vehicle", "rto_code", "rto", "registration", "rto_code", ID),
    ),
    sql=VEHICLE_SQL,
)

# ── Sighting (`§9.5`) ──────────────────────────────────────────────────────────

SIGHTING_SQL = """\
Sighting :=
SELECT canon_vrn(p.plate_text) AS vrn, p.read_id,
       p.captured_at AS seen_at, c.location_name AS location,
       p.camera_id, p.ocr_confidence AS confidence, p.speed_kmph,
       o.body_type AS body_type_seen
FROM   anpr.plate_reads p
JOIN   anpr.cameras c        ON c.camera_id = p.camera_id
LEFT JOIN anpr.observed_vehicle o ON o.read_id = p.read_id;\
"""

CAM = (JoinStep("plate_reads", "camera_id"), JoinStep("cameras", "camera_id"))
OBS = (JoinStep("plate_reads", "read_id"), JoinStep("observed_vehicle", "read_id"))

SIGHTING = GlobalView(
    relation="Sighting",
    fetches=(
        FetchSpec(
            source_id="anpr",
            relation="plate_reads",
            alias="p",
            key_predicate="plate_text = <inverted vrn>",
        ),
        FetchSpec(
            source_id="anpr",
            relation="cameras",
            alias="c",
            join="inner",
            on_left="p.camera_id",
            on_right="c.camera_id",
        ),
        FetchSpec(
            source_id="anpr",
            relation="observed_vehicle",
            alias="o",
            join="left",
            on_left="p.read_id",
            on_right="o.read_id",
        ),
    ),
    rules=(
        _r("MR-001", "Sighting", "vrn", "anpr", "plate_reads", "plate_text", CANON),
        _r("MR-034", "Sighting", "read_id", "anpr", "plate_reads", "read_id", ID),
        _r("MR-035", "Sighting", "seen_at", "anpr", "plate_reads", "captured_at", ID),
        _r(
            "MR-036", "Sighting", "location", "anpr", "cameras", "location_name", ID,
            join_path=CAM,
        ),
        _r("MR-037", "Sighting", "camera_id", "anpr", "plate_reads", "camera_id", ID),
        _r("MR-038", "Sighting", "confidence", "anpr", "plate_reads", "ocr_confidence", ID),
        _r("MR-039", "Sighting", "speed_kmph", "anpr", "plate_reads", "speed_kmph", ID),
        _r(
            "MR-040", "Sighting", "body_type_seen", "anpr", "observed_vehicle", "body_type",
            ID, join_path=OBS,
        ),
    ),
    sql=SIGHTING_SQL,
)

# ── Owner (`§9.7`) ─────────────────────────────────────────────────────────────

OWNER_SQL = """\
Owner := SELECT canon_vrn(r.registration_mark) AS vrn,
                o.owner_full_name AS owner_name,
                o.father_name,
                o.address_line AS address,
                o.city, o.state, o.pincode, o.mobile
         FROM   rto.registration r
         JOIN   rto.owner o ON o.owner_id = r.owner_id;\
"""

OWN = (JoinStep("registration", "owner_id"), JoinStep("owner", "owner_id"))

OWNER = GlobalView(
    relation="Owner",
    fetches=(
        FetchSpec(
            source_id="rto",
            relation="registration",
            alias="r",
            key_predicate="registration_mark = <inverted vrn>",
        ),
        FetchSpec(
            source_id="rto",
            relation="owner",
            alias="o",
            join="inner",
            on_left="r.owner_id",
            on_right="o.owner_id",
        ),
    ),
    rules=(
        _r("MR-041", "Owner", "vrn", "rto", "registration", "registration_mark", CANON),
        _r(
            "MR-042", "Owner", "owner_name", "rto", "owner", "owner_full_name", ID,
            join_path=OWN,
        ),
        _r("MR-043", "Owner", "father_name", "rto", "owner", "father_name", ID, join_path=OWN),
        _r("MR-044", "Owner", "address", "rto", "owner", "address_line", ID, join_path=OWN),
        _r("MR-045", "Owner", "city", "rto", "owner", "city", ID, join_path=OWN),
        _r("MR-046", "Owner", "state", "rto", "owner", "state", ID, join_path=OWN),
        _r("MR-047", "Owner", "pincode", "rto", "owner", "pincode", ID, join_path=OWN),
        _r("MR-048", "Owner", "mobile", "rto", "owner", "mobile", ID, join_path=OWN),
    ),
    sql=OWNER_SQL,
)

# ── InsuranceCover (`§9.8`) ────────────────────────────────────────────────────

INSURANCE_SQL = """\
InsuranceCover := SELECT canon_vrn(p.vehicle_regn) AS vrn,
                         p.policy_no,
                         i.insurer_name,
                         p.cover_type,
                         to_date(p.start_dt,'DD-MM-YYYY') AS valid_from,
                         to_date(p.end_dt,'DD-MM-YYYY') AS valid_to,
                         CASE
                           WHEN p.pol_status <> 'A' THEN 'INACTIVE'
                           WHEN to_date(p.end_dt,'DD-MM-YYYY') < :asof THEN 'EXPIRED'
                           WHEN to_date(p.start_dt,'DD-MM-YYYY') > :asof THEN 'NOT_STARTED'
                           ELSE 'ACTIVE'
                         END AS cover_status
                  FROM   insurance.policy p
                  JOIN   insurance.insurer i ON i.insurer_code = p.insurer_code;\
"""

INS = (JoinStep("policy", "insurer_code"), JoinStep("insurer", "insurer_code"))

INSURANCE = GlobalView(
    relation="InsuranceCover",
    fetches=(
        FetchSpec(
            source_id="insurance",
            relation="policy",
            alias="p",
            key_predicate="vehicle_regn = <inverted vrn>",
        ),
        FetchSpec(
            source_id="insurance",
            relation="insurer",
            alias="i",
            join="inner",
            on_left="p.insurer_code",
            on_right="i.insurer_code",
        ),
    ),
    rules=(
        _r("MR-014", "InsuranceCover", "vrn", "insurance", "policy", "vehicle_regn", CANON),
        _r("MR-015", "InsuranceCover", "policy_no", "insurance", "policy", "policy_no", ID),
        _r(
            "MR-017", "InsuranceCover", "insurer_name", "insurance", "insurer",
            "insurer_name", ID, join_path=INS,
        ),
        _r("MR-016", "InsuranceCover", "cover_type", "insurance", "policy", "cover_type", ID),
        _r(
            "MR-013", "InsuranceCover", "valid_from", "insurance", "policy", "start_dt",
            INS_DATE,
        ),
        _r("MR-012", "InsuranceCover", "valid_to", "insurance", "policy", "end_dt", INS_DATE),
        _r(
            "MR-011", "InsuranceCover", "cover_status", "insurance", "policy", "pol_status",
            CoverStatus(), extras=("start_dt", "end_dt"),
        ),
    ),
    sql=INSURANCE_SQL,
    parameters=("asof",),
)

# ── Legal ──────────────────────────────────────────────────────────────────────

LEGAL_SQL = """\
Legal := SELECT canon_vrn(f.registration_mark) AS vrn,
                f.fitness_valid_upto,
                f.puc_valid_upto,
                h.hp_active,
                h.financier_name AS financier
         FROM   rto.fitness f
         LEFT JOIN rto.hypothecation h ON h.registration_mark = f.registration_mark;\
"""

HYP = (
    JoinStep("fitness", "registration_mark"),
    JoinStep("hypothecation", "registration_mark"),
)

LEGAL = GlobalView(
    relation="Legal",
    fetches=(
        FetchSpec(
            source_id="rto",
            relation="fitness",
            alias="f",
            key_predicate="registration_mark = <inverted vrn>",
        ),
        FetchSpec(
            source_id="rto",
            relation="hypothecation",
            alias="h",
            join="left",
            on_left="f.registration_mark",
            on_right="h.registration_mark",
        ),
    ),
    rules=(
        _r("MR-050", "Legal", "vrn", "rto", "fitness", "registration_mark", CANON),
        _r("MR-051", "Legal", "fitness_valid_upto", "rto", "fitness", "fitness_valid_upto", ID),
        _r("MR-052", "Legal", "puc_valid_upto", "rto", "fitness", "puc_valid_upto", ID),
        _r(
            "MR-053", "Legal", "hp_active", "rto", "hypothecation", "hp_active", ID,
            join_path=HYP,
        ),
        _r(
            "MR-054", "Legal", "financier", "rto", "hypothecation", "financier_name", ID,
            join_path=HYP,
        ),
    ),
    sql=LEGAL_SQL,
)

# ── Adverse (`§9.6`, `F30` UNION ALL) ──────────────────────────────────────────

ADVERSE_SQL = """\
Adverse :=
SELECT canon_vrn(t.veh_reg_num) AS vrn, t.fir_no AS reference,
       'THEFT' AS kind, to_date(t.reported_on,'YYYY/MM/DD') AS occurred_on,
       t.police_station || ' / ' || t.recovery_status AS detail,
       t.recovery_status AS resolution
FROM   theft.theft_report t
UNION ALL
SELECT canon_vrn(s.veh_reg_num), s.cert_no,
       'SCRAPPAGE', to_date(s.scrapped_on,'YYYY/MM/DD'),
       s.facility_name,
       'OPEN'
FROM   theft.scrappage s;\
"""

ADVERSE = GlobalView(
    relation="Adverse",
    union=True,
    fetches=(
        FetchSpec(
            source_id="theft",
            relation="theft_report",
            alias="t",
            key_predicate="veh_reg_num = <inverted vrn>",
            branch="theft_report",
        ),
        FetchSpec(
            source_id="theft",
            relation="scrappage",
            alias="s",
            key_predicate="veh_reg_num = <inverted vrn>",
            branch="scrappage",
        ),
    ),
    rules=(
        _r(
            "MR-055", "Adverse", "vrn", "theft", "theft_report", "veh_reg_num", THEFT_VRN,
            branch="theft_report",
        ),
        _r(
            "MR-056", "Adverse", "reference", "theft", "theft_report", "fir_no", ID,
            branch="theft_report",
        ),
        _const(
            "MR-057", "Adverse", "kind", "THEFT",
            source="theft", source_relation="theft_report", branch="theft_report",
        ),
        _r(
            "MR-058", "Adverse", "occurred_on", "theft", "theft_report", "reported_on",
            THEFT_DATE, branch="theft_report",
        ),
        _r(
            "MR-059", "Adverse", "detail", "theft", "theft_report", "police_station",
            Concat(" / "), extras=("recovery_status",), branch="theft_report",
            requires_accepted=False,
        ),
        _r(
            "MR-030", "Adverse", "resolution", "theft", "theft_report", "recovery_status",
            ID, branch="theft_report",
        ),
        _r(
            "MR-060", "Adverse", "vrn", "theft", "scrappage", "veh_reg_num", THEFT_VRN,
            branch="scrappage",
        ),
        _r(
            "MR-061", "Adverse", "reference", "theft", "scrappage", "cert_no", ID,
            branch="scrappage",
        ),
        _const(
            "MR-062", "Adverse", "kind", "SCRAPPAGE",
            source="theft", source_relation="scrappage", branch="scrappage",
        ),
        _r(
            "MR-063", "Adverse", "occurred_on", "theft", "scrappage", "scrapped_on",
            THEFT_DATE, branch="scrappage",
        ),
        _r(
            "MR-064", "Adverse", "detail", "theft", "scrappage", "facility_name", ID,
            branch="scrappage",
        ),
        _const(
            "MR-065", "Adverse", "resolution", "OPEN",
            source="theft", source_relation="scrappage", branch="scrappage",
        ),
    ),
    sql=ADVERSE_SQL,
)

# ── Enforcement ────────────────────────────────────────────────────────────────

ENFORCEMENT_SQL = """\
Enforcement := SELECT canon_vrn(e.vehicle_id) AS vrn,
                      e.case_ref,
                      to_date(e.opened_on,'DD/MM/YYYY') AS opened_on,
                      e.category, e.severity,
                      e.status AS case_status
               FROM   morth.enforcement_case e;\
"""

ENFORCEMENT = GlobalView(
    relation="Enforcement",
    fetches=(
        FetchSpec(
            source_id="morth",
            relation="enforcement_case",
            alias="e",
            key_predicate="vehicle_id = <inverted vrn>",
        ),
    ),
    rules=(
        _r("MR-066", "Enforcement", "vrn", "morth", "enforcement_case", "vehicle_id", CANON),
        _r("MR-067", "Enforcement", "case_ref", "morth", "enforcement_case", "case_ref", ID),
        _r(
            "MR-068", "Enforcement", "opened_on", "morth", "enforcement_case", "opened_on",
            MORTH_DATE,
        ),
        _r("MR-069", "Enforcement", "category", "morth", "enforcement_case", "category", ID),
        _r("MR-070", "Enforcement", "severity", "morth", "enforcement_case", "severity", ID),
        _r(
            "MR-071", "Enforcement", "case_status", "morth", "enforcement_case", "status", ID,
        ),
    ),
    sql=ENFORCEMENT_SQL,
)

GAV_VIEWS: Final[tuple[GlobalView, ...]] = (
    VEHICLE,
    OWNER,
    INSURANCE,
    SIGHTING,
    LEGAL,
    ADVERSE,
    ENFORCEMENT,
)

VIEWS_BY_NAME: Final[dict[str, GlobalView]] = {view.relation: view for view in GAV_VIEWS}


def view_named(name: str) -> GlobalView:
    try:
        return VIEWS_BY_NAME[name]
    except KeyError as exc:
        known = ", ".join(VIEWS_BY_NAME)
        raise KeyError(f"no GAV view {name!r} — known: {known}") from exc
