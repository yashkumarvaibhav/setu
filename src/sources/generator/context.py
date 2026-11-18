"""The Part C extension tables, generated beside the Part A corpus (`C§1`, Part C).

Part C gives every registry four or five related tables instead of two or three, so that the
facts about one entity are *distributed* across tables joined by primary-key/foreign-key
edges — the structure context discovery walks. Each extension table hangs off a Part A
primary key (a plate read, a claim, an FIR, a case, a registration), so a loaded Part A
store gains them without any existing row changing.

**These rows must never disturb Part A.** They are drawn from their own generator, seeded
from the committed seed but independent of the main RNG, so adding or tuning them can never
shift a single Part A plate, owner, policy or read — the Part A fixtures, the Part B
benchmark checksums and every pinned test depend on that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from random import Random
from typing import TYPE_CHECKING, Any

from .catalog import (
    ASOF,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    SEED,
)

if TYPE_CHECKING:
    from .build import Corpus

JsonDict = dict[str, Any]

CONTEXT_SEED = SEED * 31 + 7
"""Independent of the Part A stream: draws here never consume one value from it."""

ZONE_LIMIT_URBAN = 60.0
ZONE_LIMIT_HIGHWAY = 80.0
VIOLATION_MARGIN = 15.0
WORK_ZONE_LIMIT = 50.0
TRANSFERS = 120
SURVEYORS_PER_INSURER = 2
OFFICERS = 6
FAILED_CHALLAN_PAYMENTS = 8

# Named fixtures that every Part C demonstration walks; each is guaranteed at least one
# violation so its context is never empty for want of a draw.
CONTEXT_FIXTURES: tuple[str, ...] = (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_STOLEN_UNRECOVERED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
)

SYLLABLES = (
    "vel", "qan", "dor", "mip", "zuk", "trel", "bex", "nori", "haq", "syv",
    "lom", "kex", "wib", "jur", "fend", "yop", "cag", "rint", "dax", "pel",
)
RANKS = ("Inspector", "Sub-Inspector", "Deputy Superintendent", "Head Constable")
ZONES = ("ZZ-North", "ZZ-South", "ZZ-East")
DELIVERY = ("DISPATCHED", "DELIVERED", "RETURNED_UNDELIVERED")
NOTICE_REMARKS = (
    "Notice posted to the registered address.",
    "Notice returned; addressee not found at the registered address.",
    "Notice acknowledged by a household member.",
)
FINDINGS = (
    "Damage consistent with the reported collision.",
    "Partial damage; repair estimate within the claimed amount.",
    "Pre-existing wear noted; assessed below the claimed amount.",
    "Total loss recommended after chassis inspection.",
)
SCRAP_NOTES = (
    "Chassis and engine numbers verified against the registration extract.",
    "Hulk weighed and crushed under supervision; certificate issued.",
    "Residual fluids drained; components tagged for recycling.",
)
CONDITIONS = ("INTACT", "STRIPPED", "DAMAGED")
STAGES_OPEN = ("UNDER_INVESTIGATION", "LOOKOUT_NOTICE_ISSUED", "SUSPECT_IDENTIFIED")
TRANSFER_REASONS = ("SALE", "INHERITANCE", "GIFT", "COURT_ORDER")
ACTIONS = ("NOTICE_ISSUED", "FIELD_CHECK", "ESCALATED", "FILE_NOTE")


@dataclass
class ContextCorpus:
    """The eleven extension relations, by Part C name."""

    speed_violation: list[JsonDict] = field(default_factory=list)
    violation_notice: list[JsonDict] = field(default_factory=list)
    surveyor: list[JsonDict] = field(default_factory=list)
    claim_assessment: list[JsonDict] = field(default_factory=list)
    ownership_transfer: list[JsonDict] = field(default_factory=list)
    theft_investigation: list[dict[str, str]] = field(default_factory=list)
    recovery_event: list[dict[str, str]] = field(default_factory=list)
    scrap_inspection: list[dict[str, str]] = field(default_factory=list)
    officer: list[JsonDict] = field(default_factory=list)
    case_action: list[JsonDict] = field(default_factory=list)
    challan_payment: list[JsonDict] = field(default_factory=list)

    def counts(self) -> dict[str, dict[str, int]]:
        return {
            "anpr": {
                "speed_violation": len(self.speed_violation),
                "violation_notice": len(self.violation_notice),
            },
            "insurance": {
                "surveyor": len(self.surveyor),
                "claim_assessment": len(self.claim_assessment),
            },
            "rto": {"ownership_transfer": len(self.ownership_transfer)},
            "theft": {
                "theft_investigation": len(self.theft_investigation),
                "recovery_event": len(self.recovery_event),
                "scrap_inspection": len(self.scrap_inspection),
            },
            "morth": {
                "officer": len(self.officer),
                "case_action": len(self.case_action),
                "challan_payment": len(self.challan_payment),
            },
        }


def _person(rng: Random) -> str:
    def token() -> str:
        return rng.choice(SYLLABLES).capitalize() + rng.choice(SYLLABLES)

    return f"{token()} {token()}"


def _camera_limit(camera_id: str) -> float:
    """Odd-numbered cameras sit in urban stretches, even ones on open highway."""
    return ZONE_LIMIT_URBAN if int(camera_id.rsplit("-", 1)[1]) % 2 else ZONE_LIMIT_HIGHWAY


def build_context_corpus(corpus: Corpus) -> ContextCorpus:
    """Pure function of the Part A corpus. No I/O, no draw from the Part A stream."""
    rng = Random(CONTEXT_SEED)
    out = ContextCorpus()
    _anpr(corpus, rng, out)
    _insurance(corpus, rng, out)
    _rto(corpus, rng, out)
    _theft(corpus, rng, out)
    _morth(corpus, rng, out)
    return out


def _anpr(corpus: Corpus, rng: Random, out: ContextCorpus) -> None:
    reads = {int(str(r["read_id"])): r for r in corpus.plate_reads}
    fixture_plates = {
        f"ZZ {c[2:4]} {c[4:6]} {c[6:]}" for c in CONTEXT_FIXTURES
    }
    flagged: dict[int, tuple[float, str]] = {}
    for read_id, read in reads.items():
        speed = float(str(read["speed_kmph"]))
        limit = _camera_limit(str(read["camera_id"]))
        if speed > limit + VIOLATION_MARGIN:
            flagged[read_id] = (limit, "OVERSPEED")

    fastest: dict[str, int] = {}
    for read_id, read in reads.items():
        text = str(read["plate_text"])
        if text in fixture_plates:
            best = fastest.get(text)
            if best is None or float(str(read["speed_kmph"])) > float(
                str(reads[best]["speed_kmph"])
            ):
                fastest[text] = read_id
    for read_id in fastest.values():
        if read_id not in flagged:
            flagged[read_id] = (WORK_ZONE_LIMIT, "WORK_ZONE_OVERSPEED")

    for sequence, read_id in enumerate(sorted(flagged), start=1):
        limit, kind = flagged[read_id]
        speed = float(str(reads[read_id]["speed_kmph"]))
        out.speed_violation.append(
            {
                "violation_id": f"VIO-ZZ-{sequence:06d}",
                "read_id": read_id,
                "violation_type": kind,
                "limit_kmph": limit,
                "recorded_kmph": speed,
                "severity": "MAJOR" if speed - limit >= 25.0 else "MINOR",
            }
        )

    notice_seq = 1
    forced = set(fastest.values())
    for violation in out.speed_violation:
        read_id = int(violation["read_id"])
        if read_id not in forced and rng.random() >= 0.7:
            continue
        captured = datetime.strptime(
            str(reads[read_id]["captured_at"]), "%Y-%m-%dT%H:%M:%SZ"
        ).date()
        out.violation_notice.append(
            {
                "notice_id": f"NTC-ZZ-{notice_seq:06d}",
                "violation_id": violation["violation_id"],
                "issued_on": (captured + timedelta(days=3)).isoformat(),
                "delivery_status": rng.choice(DELIVERY),
                "remarks": rng.choice(NOTICE_REMARKS),
            }
        )
        notice_seq += 1


def _insurance(corpus: Corpus, rng: Random, out: ContextCorpus) -> None:
    surveyor_seq = 1
    by_insurer: dict[str, list[str]] = {}
    for insurer in corpus.insurers:
        code = str(insurer["insurer_code"])
        for _ in range(SURVEYORS_PER_INSURER):
            surveyor_id = f"SRV-ZZ-{surveyor_seq:02d}"
            out.surveyor.append(
                {
                    "surveyor_id": surveyor_id,
                    "surveyor_name": _person(rng),
                    "city": rng.choice(("Cohortpur", "Fixturebad", "Seednagar")),
                    "insurer_code": code,
                }
            )
            by_insurer.setdefault(code, []).append(surveyor_id)
            surveyor_seq += 1

    insurer_of = {str(p["policy_no"]): str(p["insurer_code"]) for p in corpus.policies}
    for number, claim in enumerate(corpus.claims, start=1):
        pool = by_insurer[insurer_of[str(claim["policy_no"])]]
        claimed = float(str(claim["claim_amount_inr"]))
        filed = datetime.strptime(str(claim["claim_dt"]), "%d-%m-%Y").date()
        out.claim_assessment.append(
            {
                "assessment_id": f"ASM-ZZ-{number:06d}",
                "claim_id": claim["claim_id"],
                "surveyor_id": rng.choice(pool),
                "assessed_amount_inr": f"{round(claimed * rng.uniform(0.7, 1.05), 2):.2f}",
                "finding": rng.choice(FINDINGS),
                "assessed_on": (filed + timedelta(days=9)).strftime("%d-%m-%Y"),
            }
        )


def _rto(corpus: Corpus, rng: Random, out: ContextCorpus) -> None:
    owners = [int(str(o["owner_id"])) for o in corpus.owners]
    registrations = {str(r["registration_mark"]): r for r in corpus.registrations}
    chosen: list[str] = []
    for canon in CONTEXT_FIXTURES:
        mark = f"{canon[:2]}-{canon[2:4]}-{canon[4:6]}-{canon[6:]}"
        if mark in registrations:
            chosen.append(mark)
    pool = sorted(set(registrations) - set(chosen))
    chosen.extend(rng.sample(pool, TRANSFERS - len(chosen)))
    for number, mark in enumerate(sorted(chosen), start=1):
        registration = registrations[mark]
        current = int(str(registration["owner_id"]))
        previous = rng.choice([owner for owner in owners if owner != current])
        registered = date.fromisoformat(str(registration["registered_on"]))
        earliest = registered + timedelta(days=120)
        latest = ASOF - timedelta(days=20)
        span = max((latest - earliest).days, 1)
        out.ownership_transfer.append(
            {
                "transfer_id": f"TRF-ZZ-{number:06d}",
                "registration_mark": mark,
                "from_owner_id": previous,
                "to_owner_id": current,
                "transferred_on": (earliest + timedelta(days=rng.randint(0, span))).isoformat(),
                "reason": rng.choice(TRANSFER_REASONS),
            }
        )


def _theft(corpus: Corpus, rng: Random, out: ContextCorpus) -> None:
    camera_places = [str(c["location_name"]) for c in corpus.cameras]
    for number, report in enumerate(corpus.theft_reports, start=1):
        reported = datetime.strptime(report["reported_on"], "%Y/%m/%d").date()
        recovered = report["recovery_status"] == "RECOVERED"
        stage = "CLOSED_RECOVERED" if recovered else rng.choice(STAGES_OPEN)
        out.theft_investigation.append(
            {
                "investigation_id": f"INV-ZZ-{number:06d}",
                "fir_no": report["fir_no"],
                "investigating_officer": _person(rng),
                "stage": stage,
                "last_update_on": (reported + timedelta(days=4)).strftime("%Y/%m/%d"),
                "summary": (
                    "Vehicle located and handed back to the complainant."
                    if recovered
                    else "Lookout notice circulated to highway units and camera operators."
                ),
            }
        )
        if recovered:
            out.recovery_event.append(
                {
                    "recovery_id": f"REC-ZZ-{len(out.recovery_event) + 1:06d}",
                    "fir_no": report["fir_no"],
                    "recovered_on": (reported + timedelta(days=6)).strftime("%Y/%m/%d"),
                    "recovery_location": rng.choice(camera_places),
                    "vehicle_condition": rng.choice(CONDITIONS),
                }
            )
    for number, scrap in enumerate(corpus.scrappage, start=1):
        scrapped = datetime.strptime(scrap["scrapped_on"], "%Y/%m/%d").date()
        out.scrap_inspection.append(
            {
                "inspection_id": f"SIN-ZZ-{number:06d}",
                "cert_no": scrap["cert_no"],
                "inspector_name": _person(rng),
                "inspected_on": (scrapped - timedelta(days=2)).strftime("%Y/%m/%d"),
                "outcome": rng.choice(("PASSED", "PASSED_WITH_OBSERVATION")),
                "notes": rng.choice(SCRAP_NOTES),
            }
        )


def _morth(corpus: Corpus, rng: Random, out: ContextCorpus) -> None:
    for number in range(1, OFFICERS + 1):
        out.officer.append(
            {
                "officer_id": f"OFF-ZZ-{number:02d}",
                "officer_name": _person(rng),
                "rank": RANKS[(number - 1) % len(RANKS)],
                "zone": ZONES[(number - 1) % len(ZONES)],
                "posted_on": (date(2023, 4, 1) + timedelta(days=45 * number)).strftime(
                    "%d/%m/%Y"
                ),
            }
        )
    officer_ids = [str(o["officer_id"]) for o in out.officer]
    sequence = 1
    for case in corpus.enforcement_cases:
        opened = datetime.strptime(str(case["opened_on"]), "%d/%m/%Y").date()
        for step in range(rng.randint(1, 3)):
            action = ACTIONS[step % len(ACTIONS)] if step else "NOTICE_ISSUED"
            out.case_action.append(
                {
                    "action_id": f"ACT-ZZ-2026-{sequence:06d}",
                    "case_ref": case["case_ref"],
                    "officer_id": rng.choice(officer_ids),
                    "action": action,
                    "taken_on": (opened + timedelta(days=2 + step * 3)).strftime("%d/%m/%Y"),
                    "remarks": f"{action.replace('_', ' ').capitalize()} recorded on the file.",
                }
            )
            sequence += 1
    failing = rng.sample(
        [str(c["challan_no"]) for c in corpus.challans],
        min(FAILED_CHALLAN_PAYMENTS, len(corpus.challans)),
    )
    issued = {str(c["challan_no"]): str(c["issued_on"]) for c in corpus.challans}
    for number, challan_no in enumerate(sorted(failing), start=1):
        attempted = datetime.strptime(issued[challan_no], "%d/%m/%Y").date() + timedelta(days=5)
        out.challan_payment.append(
            {
                "receipt_no": f"RCP-ZZ-2026-{number:06d}",
                "challan_no": challan_no,
                "attempted_on": attempted.strftime("%d/%m/%Y"),
                "payment_mode": rng.choice(("UPI", "CARD", "COUNTER")),
                "amount_inr": 2000,
                "status": "FAILED",
            }
        )
