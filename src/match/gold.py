"""The hand-labelled gold set (`SETU-0020` step 6, `§8.3`, `C§9`).

Sixty `source-attribute → global-attribute` pairs, each labelled a match or not. `§8.3`
says the system "reports its own matcher's precision and recall against a hand-labelled
gold set of 60 pairs"; `SETU-0024` computes those numbers against this file.

**Labelled before any score existed.** That is the whole point and it is the one property
a reader cannot verify from the file itself, so it is worth stating plainly: these labels
were written from `§4`'s five schemas and `§7`'s mediated schema, in `SETU-0020`, before
`Lsim`, `Ssim` or `Isim` was implemented. A gold set adjusted after seeing scores measures
nothing but the adjuster's patience.

The set is built to be **hard in both directions**, because a gold set of obvious pairs
reports a number that means nothing:

* Every `H13` false friend is present and labelled **not a match**. `theft.recovery_status`,
  `morth.status` and `insurance.pol_status` are three columns that score high on every
  name-similarity measure and mean three unrelated things. `C§9`'s warning — similarity is
  not equivalence — has to be measurable, and a matcher that never says no has not been
  demonstrated.
* Pairs that are true but linguistically invisible are present as **matches**:
  `morth.vehicle_id → Vehicle.vrn` shares no distinguishing token (`D-027`), and
  `insurance.start_dt → InsuranceCover.valid_from` shares none at all. Both should be
  found by the instance and structural signals; if the matcher misses them, recall must
  drop rather than the gold set being softened.
* Near misses are present as non-matches: `Vehicle.registered_on` against
  `Adverse.occurred_on`, `chassis_no` against `engine_no`.

Sixty exactly, and the trimming was deliberate. Seventy-one were labelled first; eleven
matches whose names are simply identical on both sides — `model`, `fuel`, `city`,
`camera_id` — were dropped to reach the number `§8.3` publishes. Dropping the easiest
pairs rather than a random eleven leaves the set harder and therefore more informative,
while enough straightforward correspondences remain that precision and recall are
measured against a representative mix rather than an adversarial one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class GoldPair:
    """One labelled correspondence candidate."""

    source_id: str
    source_relation: str
    source_attribute: str
    global_relation: str
    global_attribute: str
    is_match: bool
    note: str = ""

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (
            self.source_id,
            self.source_relation,
            self.source_attribute,
            self.global_relation,
            self.global_attribute,
        )

    def describe(self) -> str:
        arrow = "==" if self.is_match else "!="
        return (
            f"{self.source_id}.{self.source_relation}.{self.source_attribute} "
            f"{arrow} {self.global_relation}.{self.global_attribute}"
        )


def _m(s: str, sr: str, sa: str, gr: str, ga: str, note: str = "") -> GoldPair:
    return GoldPair(s, sr, sa, gr, ga, True, note)


def _x(s: str, sr: str, sa: str, gr: str, ga: str, note: str = "") -> GoldPair:
    return GoldPair(s, sr, sa, gr, ga, False, note)


GOLD_SET: Final[tuple[GoldPair, ...]] = (
    # ── the shared key: five names, one global attribute (H1, §4.6) ─────────────
    _m("anpr", "plate_reads", "plate_text", "Vehicle", "vrn", "spaced; H1"),
    _m("insurance", "policy", "vehicle_regn", "Vehicle", "vrn", "compact; H1"),
    _m("rto", "registration", "registration_mark", "Vehicle", "vrn", "hyphenated; anchor"),
    _m("theft", "theft_report", "veh_reg_num", "Vehicle", "vrn", "lowercase; H1"),
    _m("morth", "enforcement_case", "vehicle_id", "Vehicle", "vrn", "Isim finds this; D-027"),
    _m("theft", "scrappage", "veh_reg_num", "Vehicle", "vrn", "second relation, same key"),
    _m("morth", "challan", "vehicle_id", "Vehicle", "vrn", "second collection, same key"),
    _m("rto", "fitness", "registration_mark", "Vehicle", "vrn", "anchor repeats; D-004"),
    _m("rto", "hypothecation", "registration_mark", "Vehicle", "vrn", "anchor repeats"),
    # ── Vehicle ────────────────────────────────────────────────────────────────
    _m("rto", "registration", "make", "Vehicle", "make"),
    _m("rto", "registration", "vehicle_class", "Vehicle", "vehicle_class"),
    _m("rto", "registration", "chassis_no", "Vehicle", "chassis_no"),
    _m("rto", "registration", "engine_no", "Vehicle", "engine_no"),
    _m("rto", "registration", "registered_on", "Vehicle", "registered_on", "the typed DATE; H3"),
    _m("rto", "registration", "rto_code", "Vehicle", "rto_code"),
    # ── Owner: the granularity conflict (H4) ───────────────────────────────────
    _m("rto", "owner", "owner_full_name", "Owner", "owner_name", "one column; H4"),
    _m("rto", "owner", "father_name", "Owner", "father_name"),
    _m("rto", "owner", "address_line", "Owner", "address"),
    _x(
        "morth", "enforcement_case", "reported_by_first_name", "Owner", "owner_name",
        "H4: HALF a name. The derived mapping (§9.7) concatenates two fields; neither "
        "half alone is the correspondence, and a matcher calling it one would compile a "
        "rule that drops the surname.",
    ),
    _x(
        "morth", "enforcement_case", "reported_by_last_name", "Owner", "owner_name",
        "H4: other half",
    ),
    # ── InsuranceCover ─────────────────────────────────────────────────────────
    _m("insurance", "policy", "policy_no", "InsuranceCover", "policy_no"),
    _m("insurance", "insurer", "insurer_name", "InsuranceCover", "insurer_name"),
    _m("insurance", "policy", "cover_type", "InsuranceCover", "cover_type"),
    _m("insurance", "policy", "start_dt", "InsuranceCover", "valid_from", "no shared token; H3"),
    _m("insurance", "policy", "end_dt", "InsuranceCover", "valid_to", "no shared token; H3"),
    _m("insurance", "policy", "pol_status", "InsuranceCover", "cover_status", "H6 vocabulary"),
    _x("insurance", "policy", "premium_inr", "InsuranceCover", "cover_type", "money, not a type"),
    _x(
        "insurance", "claim", "claim_dt", "InsuranceCover", "valid_from",
        "a claim date is not cover start",
    ),
    _x(
        "insurance", "claim", "claim_status", "InsuranceCover", "cover_status",
        "claim state != cover state",
    ),
    # ── Sighting ───────────────────────────────────────────────────────────────
    _m("anpr", "plate_reads", "read_id", "Sighting", "read_id"),
    _m("anpr", "plate_reads", "captured_at", "Sighting", "seen_at", "the only TIMESTAMP; H3"),
    _m("anpr", "plate_reads", "ocr_confidence", "Sighting", "confidence"),
    _m("anpr", "cameras", "location_name", "Sighting", "location"),
    _m("anpr", "observed_vehicle", "body_type", "Sighting", "body_type_seen"),
    _x(
        "anpr", "observed_vehicle", "body_type", "Vehicle", "vehicle_class",
        "What a camera THINKS it saw is not what the registry says it is. §12.1 step 3 "
        "uses their agreement as corroborating evidence — which requires them to be two "
        "attributes, not one.",
    ),
    _x("anpr", "plate_reads", "lane_no", "Sighting", "read_id", "a lane is not an identifier"),
    _x("anpr", "cameras", "jurisdiction", "Vehicle", "rto_code", "near miss; different authority"),
    # ── Legal: acronyms (H5) ───────────────────────────────────────────────────
    _m("rto", "fitness", "fitness_valid_upto", "Legal", "fitness_valid_upto"),
    _m("rto", "fitness", "puc_valid_upto", "Legal", "puc_valid_upto", "H5 acronym"),
    _m("rto", "hypothecation", "hp_active", "Legal", "hp_active", "H5 acronym"),
    _m("rto", "hypothecation", "financier_name", "Legal", "financier"),
    _x(
        "rto", "fitness", "puc_valid_upto", "Legal", "fitness_valid_upto",
        "two different validities",
    ),
    # ── Adverse: theft and scrappage unioned ───────────────────────────────────
    _m("theft", "theft_report", "fir_no", "Adverse", "reference", "H5 acronym"),
    _m("theft", "scrappage", "cert_no", "Adverse", "reference", "the other kind's reference"),
    _m("theft", "theft_report", "reported_on", "Adverse", "occurred_on", "H3 third format"),
    _m("theft", "scrappage", "scrapped_on", "Adverse", "occurred_on"),
    _m("theft", "theft_report", "recovery_status", "Adverse", "resolution", "H13 TRUE side"),
    _x(
        "theft", "scrappage", "hulk_weight_kg", "Adverse", "detail",
        "a weight is not a description",
    ),
    _x("rto", "registration", "registered_on", "Adverse", "occurred_on", "near miss: two dates"),
    _x("rto", "registration", "chassis_no", "Vehicle", "engine_no", "near miss: two part numbers"),
    # ── Enforcement ────────────────────────────────────────────────────────────
    _m("morth", "enforcement_case", "case_ref", "Enforcement", "case_ref"),
    _m("morth", "enforcement_case", "opened_on", "Enforcement", "opened_on", "H3 fourth format"),
    _m("morth", "enforcement_case", "status", "Enforcement", "case_status", "H13 TRUE side"),
    _m("morth", "challan", "issued_on", "Enforcement", "opened_on", "a challan is enforcement"),
    # ── H13: the false friends, all of them, all non-matches ───────────────────
    _x(
        "insurance", "policy", "pol_status", "Adverse", "resolution",
        "H13. Both are 'status'. One says whether a POLICY is active; the other whether "
        "a STOLEN VEHICLE was recovered. Mapping them together would let a lapsed policy "
        "read as an unrecovered theft.",
    ),
    _x(
        "insurance", "policy", "pol_status", "Enforcement", "case_status",
        "H13. A policy's state is not a Ministry case's state.",
    ),
    _x(
        "theft", "theft_report", "recovery_status", "InsuranceCover", "cover_status",
        "H13. Recovery of a stolen vehicle is not insurance cover.",
    ),
    _x(
        "theft", "theft_report", "recovery_status", "Enforcement", "case_status",
        "H13. RECOVERED is not CLOSED — a recovered vehicle can still have an open case.",
    ),
    _x(
        "morth", "enforcement_case", "status", "InsuranceCover", "cover_status",
        "H13. A case being OPEN says nothing about whether the vehicle is insured.",
    ),
    _x(
        "morth", "enforcement_case", "status", "Adverse", "resolution",
        "H13. The third pairing of the three 'status' columns, and the subtlest: both "
        "carry OPEN, which makes them look identical on values as well as on names.",
    ),
)

FALSE_FRIENDS: Final[tuple[GoldPair, ...]] = tuple(
    pair
    for pair in GOLD_SET
    if not pair.is_match and pair.note.startswith("H13")
)
"""The `H13` pairs specifically. `SETU-0024` must show the matcher rejecting every one."""

MATCHES: Final[tuple[GoldPair, ...]] = tuple(p for p in GOLD_SET if p.is_match)
NON_MATCHES: Final[tuple[GoldPair, ...]] = tuple(p for p in GOLD_SET if not p.is_match)
