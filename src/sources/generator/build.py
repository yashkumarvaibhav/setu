"""Build the §6 corpus: 500-vehicle universe, fourteen cohorts, five isolated datasets."""

from __future__ import annotations

import csv
import io
import json
import shutil
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from random import Random

from .catalog import (
    ASOF,
    CAMERAS,
    COHORT_SIZES,
    DUAL_OWNERS,
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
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
    INSURED_NO_ANPR,
    MORTH_CASES,
    MUST_SIGHT,
    NAMED_STANDING,
    OCR_READS,
    RESERVED_PATTERN,
    RESERVED_STATE,
    RTO_OWNERS,
    RTO_VEHICLES,
    SCRAPPAGE_ROWS,
    SEED,
    SIGHTED_NOT_IN_RTO,
    SIGHTING_DAYS,
    TARGET_POLICIES,
    TARGET_READS,
    THEFT_REPORTS,
)
from .context import ContextCorpus, build_context_corpus
from .documents import build_documents
from .plates import Plate, iter_reserved_plates

SYLLABLES: tuple[str, ...] = (
    "vel",
    "qan",
    "dor",
    "mip",
    "zuk",
    "trel",
    "bex",
    "nori",
    "haq",
    "syv",
    "lom",
    "kex",
    "wib",
    "jur",
    "fend",
    "yop",
    "cag",
    "rint",
    "dax",
    "pel",
)
CITIES: tuple[str, ...] = (
    "Cohortpur",
    "Fixturebad",
    "Seednagar",
    "Manifeston",
    "Synthetika",
)
COLOURS: tuple[str, ...] = ("WHITE", "SILVER", "BLACK", "BLUE", "RED", "GREY")
COVER_TYPES: tuple[str, ...] = ("COMPREHENSIVE", "THIRD_PARTY", "OWN_DAMAGE")
INSURERS: tuple[tuple[str, str, str], ...] = (
    ("SYNCO", "Synthetica Cover Ltd", "IRDAN-ZZ-001"),
    ("QORIN", "Qorin Assurance", "IRDAN-ZZ-002"),
    ("VELPRO", "Veltan Protection", "IRDAN-ZZ-003"),
    ("MIPSH", "Mipshield Bharat", "IRDAN-ZZ-004"),
    ("TRELP", "Trelpark General", "IRDAN-ZZ-005"),
)
# make, model, variant, fuel, vehicle_class, body_type, axles
KINDS: tuple[tuple[str, str, str, str, str, str, int], ...] = (
    ("Vahan", "Hatch", "LX", "PETROL", "LMV", "HATCHBACK", 2),
    ("Vahan", "Sedan", "GL", "PETROL", "LMV", "SEDAN", 2),
    ("Vahan", "Cruiser", "ZX", "DIESEL", "LMV", "SUV", 2),
    ("Haulor", "Lorry", "9T", "DIESEL", "HGV", "TRUCK", 4),
    ("Haulor", "Van", "1.5", "DIESEL", "LMV-TR", "LCV", 2),
    ("Zipmoto", "Comet", "125", "PETROL", "MCWG", "HATCHBACK", 2),
    ("Current", "Nex", "EV", "EV", "LMV", "HATCHBACK", 2),
    ("Dualfuel", "Mix", "CNG", "CNG", "LMV", "SEDAN", 2),
    ("Dualfuel", "Mixh", "HYB", "HYBRID", "LMV", "SEDAN", 2),
    ("Vahan", "Estate", "SX", "DIESEL", "LMV", "SUV", 2),
)

WINDOW_START = ASOF - timedelta(days=SIGHTING_DAYS - 1)
ORDINARY = "ordinary_insured"
SILENT_SCRAP = 10
CHALLANS = 20
CLAIMS = 30
HYPOTHECATIONS = 80
FILLER = RTO_VEHICLES - sum(COHORT_SIZES.values())


JsonDict = dict[str, object]


@dataclass
class Vehicle:
    canon: str
    standing: str
    in_rto: bool = True
    ocr_subs: int = 0
    no_anpr: bool = False
    silent_scrap: bool = False
    owner_id: int = 0
    first_name: str = ""
    last_name: str = ""
    father_name: str = ""
    address_line: str = ""
    city: str = ""
    state: str = "Zed Pradesh"
    pincode: str = "000001"
    mobile: str = ""
    make: str = ""
    model: str = ""
    variant: str = ""
    fuel: str = ""
    vehicle_class: str = ""
    body_type: str = ""
    axle_count: int = 2
    colour: str = "WHITE"
    registered_on: date = ASOF
    rto_code: str = ""
    mismatch_body: bool = False

    @property
    def plate(self) -> Plate:
        return Plate(self.canon)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass
class Corpus:
    cameras: list[JsonDict]
    plate_reads: list[JsonDict]
    observed_vehicle: list[JsonDict]
    insurers: list[JsonDict]
    policies: list[JsonDict]
    claims: list[JsonDict]
    owners: list[JsonDict]
    registrations: list[JsonDict]
    fitness: list[JsonDict]
    hypothecation: list[JsonDict]
    theft_reports: list[dict[str, str]]
    scrappage: list[dict[str, str]]
    enforcement_cases: list[JsonDict]
    challans: list[JsonDict]
    fixtures: JsonDict
    vehicles: list[Vehicle] = field(repr=False, default_factory=list)
    image_truth: dict[int, str] = field(repr=False, default_factory=dict)
    documents: list[JsonDict] = field(repr=False, default_factory=list)
    """Part C unstructured documents (free text), seeded independently of every other stream."""
    context: ContextCorpus = field(repr=False, default_factory=ContextCorpus)
    """Part C extension tables. Filled after the Part A corpus is complete, from an
    independent random stream, so no Part A value depends on it."""


class PlatePool:
    def __init__(self) -> None:
        self._iter: Iterator[str] = iter_reserved_plates()
        self._used: set[str] = set()

    def reserve(self, canon: str) -> str:
        Plate(canon)  # validates the reserved block
        self._used.add(canon)
        return canon

    def next(self) -> str:
        for canon in self._iter:
            if canon not in self._used:
                self._used.add(canon)
                return canon
        raise RuntimeError("reserved test block exhausted")


def _token(rng: Random) -> str:
    return rng.choice(SYLLABLES).capitalize() + rng.choice(SYLLABLES)


def _fmt_ts(day: date, hour: int, minute: int, second: int) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _dump_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )


def _dump_csv(path: Path, rows: Sequence[Mapping[str, str]], fieldnames: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(fieldnames), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row[key] for key in fieldnames})
    path.write_text(buf.getvalue(), encoding="utf-8")


def _sort_dicts(rows: list[JsonDict], key: str) -> list[JsonDict]:
    return sorted(rows, key=lambda row: str(row[key]))


def _build_cameras() -> list[JsonDict]:
    rows: list[JsonDict] = []
    letters = "ABC"
    for i in range(1, CAMERAS + 1):
        rows.append(
            {
                "camera_id": f"CAM-ZZ-{i:02d}",
                "location_name": f"Fixture km {i * 7}",
                "latitude": round(21.0 + i * 0.17, 4),
                "longitude": round(78.0 + i * 0.13, 4),
                "highway_code": f"NH-ZZ-{i}",
                "jurisdiction": f"ZZ0{letters[(i - 1) % 3]}",
            }
        )
    return rows


def _populate_identity(vehicle: Vehicle, rng: Random) -> None:
    vehicle.first_name = _token(rng)
    vehicle.last_name = _token(rng)
    vehicle.father_name = _token(rng) + " " + _token(rng)
    vehicle.city = rng.choice(CITIES)
    vehicle.address_line = f"{rng.randint(1, 98)} Generator Lane"
    vehicle.pincode = f"00000{rng.randint(1, 9)}"
    kind = rng.choice(KINDS)
    (
        vehicle.make,
        vehicle.model,
        vehicle.variant,
        vehicle.fuel,
        vehicle.vehicle_class,
        vehicle.body_type,
        vehicle.axle_count,
    ) = kind
    vehicle.colour = rng.choice(COLOURS)
    span = (date(2025, 6, 1) - date(2018, 1, 1)).days
    vehicle.registered_on = date(2018, 1, 1) + timedelta(days=rng.randint(0, span))
    vehicle.rto_code = f"{RESERVED_STATE}{vehicle.plate.rto}"


def generate_corpus(seed: int = SEED) -> Corpus:
    """Pure function: one seed, one corpus. No I/O."""
    rng = Random(seed)
    pool = PlatePool()
    for canon in NAMED_STANDING:
        pool.reserve(canon)
    pool.reserve(FIXTURE_SIGHTED_NOT_IN_RTO)

    by_standing: dict[str, list[str]] = {name: [] for name in COHORT_SIZES}
    for canon, standing in NAMED_STANDING.items():
        by_standing[standing].append(canon)
    vehicles: list[Vehicle] = []
    for standing, size in COHORT_SIZES.items():
        plates = list(by_standing[standing])
        while len(plates) < size:
            plates.append(pool.next())
        for canon in plates:
            vehicles.append(Vehicle(canon=canon, standing=standing))
    for _ in range(FILLER):
        vehicles.append(Vehicle(canon=pool.next(), standing=ORDINARY))
    assert len(vehicles) == RTO_VEHICLES

    lookup = {v.canon: v for v in vehicles}

    # Overlays are assigned in an order that cannot conflict: a vehicle that must
    # be sighted (stolen/scrapped, OCR, the named never-insured) is never also
    # marked no_anpr, because a missing sighting would delete the thing the
    # cohort exists to prove.
    lookup[FIXTURE_INSURED_NO_ANPR].no_anpr = True
    no_anpr_block = {
        FIXTURE_INSURED_NO_ANPR,
        FIXTURE_OCR_CORRUPTED,
        FIXTURE_INSUFFICIENT_EVIDENCE,
        FIXTURE_NEVER_INSURED,
    }
    no_anpr_eligible = [
        v
        for v in vehicles
        if v.canon not in no_anpr_block
        and v.standing not in MUST_SIGHT
        and v.standing != "never_insured"
    ]
    for vehicle in rng.sample(no_anpr_eligible, INSURED_NO_ANPR - 1):
        vehicle.no_anpr = True

    never = [
        v
        for v in vehicles
        if v.standing == "never_insured" and v.canon != FIXTURE_NEVER_INSURED
    ]
    silent = rng.sample(never, SILENT_SCRAP)
    for vehicle in silent:
        vehicle.silent_scrap = True
        vehicle.no_anpr = True

    ocr_named = (FIXTURE_OCR_CORRUPTED, FIXTURE_INSUFFICIENT_EVIDENCE)
    lookup[FIXTURE_OCR_CORRUPTED].ocr_subs = 1
    lookup[FIXTURE_INSUFFICIENT_EVIDENCE].ocr_subs = 4
    ocr_eligible = [
        v
        for v in vehicles
        if v.canon not in ocr_named
        and not v.no_anpr
        and len(v.plate.confusable_indices()) >= 1
    ]
    for vehicle in rng.sample(ocr_eligible, OCR_READS - len(ocr_named)):
        vehicle.ocr_subs = 1

    lookup[FIXTURE_OWNER_WITH_TWO_VEHICLES].owner_id = 1
    lookup[FIXTURE_OWNER_WITH_TWO_VEHICLES_B].owner_id = 1
    paired = {
        FIXTURE_OWNER_WITH_TWO_VEHICLES,
        FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    }
    pair_pool = [v for v in vehicles if v.canon not in paired]
    rng.shuffle(pair_pool)
    owner_id = 2
    idx = 0
    while owner_id <= DUAL_OWNERS:
        a = pair_pool[idx]
        b = pair_pool[idx + 1]
        a.owner_id = owner_id
        b.owner_id = owner_id
        paired.add(a.canon)
        paired.add(b.canon)
        idx += 2
        owner_id += 1
    next_owner = DUAL_OWNERS + 1
    for vehicle in vehicles:
        if vehicle.owner_id == 0:
            vehicle.owner_id = next_owner
            next_owner += 1
    assert next_owner - 1 == RTO_OWNERS

    for vehicle in vehicles:
        _populate_identity(vehicle, rng)
    # Dual-owned vehicles share one owner record: copy identity from A onto B
    # and onto any later pair by owner_id.
    by_owner: dict[int, list[Vehicle]] = {}
    for vehicle in vehicles:
        by_owner.setdefault(vehicle.owner_id, []).append(vehicle)
    for group in by_owner.values():
        head = group[0]
        for other in group[1:]:
            other.first_name = head.first_name
            other.last_name = head.last_name
            other.father_name = head.father_name
            other.address_line = head.address_line
            other.city = head.city
            other.pincode = head.pincode
            other.mobile = head.mobile
        for member in group:
            member.mobile = f"500{head.owner_id:07d}"

    mismatch_pool = [v for v in vehicles if v.ocr_subs == 0]
    for vehicle in rng.sample(mismatch_pool, 15):
        vehicle.mismatch_body = True

    unregistered: list[Vehicle] = []
    for n in range(1, SIGHTED_NOT_IN_RTO + 1):
        canon = f"ZZ9ZAA{n:04d}"
        pool.reserve(canon)
        unregistered.append(
            Vehicle(canon=canon, standing="sighted_not_in_rto", in_rto=False)
        )
    for vehicle in unregistered:
        _populate_identity(vehicle, rng)
        vehicle.no_anpr = False

    cameras = _build_cameras()
    camera_ids = [str(row["camera_id"]) for row in cameras]

    insurers: list[JsonDict] = [
        {
            "insurer_code": code,
            "insurer_name": name,
            "irdai_licence": licence,
        }
        for code, name, licence in INSURERS
    ]

    policies: list[JsonDict] = []
    policy_seq = 1

    def add_policy(
        vehicle: Vehicle,
        *,
        start: date,
        end: date,
        status: str,
        insurer: str | None = None,
    ) -> str:
        nonlocal policy_seq
        code = insurer if insurer is not None else INSURERS[policy_seq % len(INSURERS)][0]
        number = f"{code}{ASOF.year}{policy_seq:07d}"
        policy_seq += 1
        policies.append(
            {
                "policy_no": number,
                "vehicle_regn": vehicle.plate.compact,
                "insurer_code": code,
                "cover_type": rng.choice(COVER_TYPES),
                "start_dt": start.strftime("%d-%m-%Y"),
                "end_dt": end.strftime("%d-%m-%Y"),
                "premium_inr": f"{rng.randint(8000, 45000)}.{rng.randint(0, 99):02d}",
                "pol_status": status,
            }
        )
        return number

    renewal_eligible: list[Vehicle] = []
    for vehicle in vehicles:
        standing = vehicle.standing
        if standing == "never_insured":
            continue
        if standing in {"clean_insured", ORDINARY}:
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=400),
                end=ASOF + timedelta(days=400),
                status="A",
            )
            renewal_eligible.append(vehicle)
        elif standing == "expired_lt_30_days":
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=400),
                end=ASOF - timedelta(days=12),
                status="L",
            )
        elif standing == "expired_gt_1_year":
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=800),
                end=ASOF - timedelta(days=400),
                status="X",
            )
        elif standing in {"stolen_unrecovered", "stolen_recovered", "scrapped_still_sighted"}:
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=400),
                end=ASOF + timedelta(days=400),
                status="A",
            )
            renewal_eligible.append(vehicle)
        elif standing == "cancelled_only":
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=120),
                end=ASOF + timedelta(days=240),
                status="C",
            )
        elif standing == "future_only":
            add_policy(
                vehicle,
                start=ASOF + timedelta(days=45),
                end=ASOF + timedelta(days=410),
                status="A",
            )
        elif standing == "overlapping_policies":
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=200),
                end=ASOF + timedelta(days=90),
                status="A",
                insurer=INSURERS[0][0],
            )
            add_policy(
                vehicle,
                start=ASOF - timedelta(days=40),
                end=ASOF + timedelta(days=300),
                status="A",
                insurer=INSURERS[1][0],
            )

    needed_renewals = TARGET_POLICIES - len(policies)
    for vehicle in rng.sample(renewal_eligible, needed_renewals):
        add_policy(
            vehicle,
            start=ASOF - timedelta(days=800),
            end=ASOF - timedelta(days=401),
            status="X",
        )
    assert len(policies) == TARGET_POLICIES

    claim_rows: list[JsonDict] = []
    claimable = [
        p
        for p in policies
        if str(p["pol_status"]) in {"L", "X", "A"} and str(p["vehicle_regn"])
    ]
    for i, policy in enumerate(rng.sample(claimable, CLAIMS), start=1):
        claim_rows.append(
            {
                "claim_id": f"CLM-ZZ-{i:06d}",
                "policy_no": policy["policy_no"],
                "claim_dt": str(policy["start_dt"]),
                "claim_amount_inr": f"{rng.randint(5000, 80000)}.00",
                "claim_status": rng.choice(("OPEN", "SETTLED", "REJECTED")),
            }
        )

    # Timeline anomalies: registration after the sighting window has begun.
    late = rng.sample([v for v in vehicles if not v.no_anpr], 8)
    for vehicle in late:
        vehicle.registered_on = ASOF - timedelta(days=5)

    seen: list[Vehicle] = [v for v in vehicles if not v.no_anpr] + unregistered
    base_reads = 9 * len(seen)
    n_extra = TARGET_READS - base_reads
    if n_extra < 0 or n_extra > len(seen):
        raise AssertionError(
            f"cannot hit {TARGET_READS} reads with {len(seen)} sighted vehicles"
        )
    extras = set(rng.sample([v.canon for v in seen], n_extra))

    plate_reads: list[JsonDict] = []
    observed: list[JsonDict] = []
    read_id = 1
    image_truth: dict[int, str] = {}
    for vehicle in sorted(seen, key=lambda item: item.canon):
        n_reads = 10 if vehicle.canon in extras else 9
        days = sorted(rng.sample(range(SIGHTING_DAYS), n_reads))
        corrupt_at = n_reads - 1 if vehicle.ocr_subs else None
        event_day: date | None = None
        if vehicle.standing in MUST_SIGHT:
            event_day = WINDOW_START + timedelta(days=20)
            days[-1] = max(days[-1], 25)
        for slot, offset in enumerate(days):
            captured = WINDOW_START + timedelta(days=offset)
            if event_day is not None and slot == n_reads - 1:
                captured = event_day + timedelta(days=5 + slot)
                if captured > ASOF:
                    captured = ASOF
            plate_text = vehicle.plate.spaced
            confidence = float(f"{rng.uniform(0.90, 0.99):.4f}")
            if corrupt_at is not None and slot == corrupt_at:
                plate_text = vehicle.plate.corrupt(rng, vehicle.ocr_subs)
                confidence = float(f"{rng.uniform(0.40, 0.70):.4f}")
            camera_id = rng.choice(camera_ids)
            plate_reads.append(
                {
                    "read_id": read_id,
                    "plate_text": plate_text,
                    "ocr_confidence": confidence,
                    "camera_id": camera_id,
                    "captured_at": _fmt_ts(
                        captured,
                        rng.randint(5, 21),
                        rng.randint(0, 59),
                        rng.randint(0, 59),
                    ),
                    "lane_no": rng.randint(1, 4),
                    "speed_kmph": float(f"{rng.uniform(28.0, 96.0):.1f}"),
                    "image_ref": f"blob:zz:{read_id:06d}",
                }
            )
            image_truth[read_id] = vehicle.canon
            seen_body = vehicle.body_type
            if vehicle.mismatch_body:
                seen_body = "SUV" if vehicle.body_type != "SUV" else "SEDAN"
            observed.append(
                {
                    "read_id": read_id,
                    "body_type": seen_body,
                    "colour_seen": vehicle.colour,
                    "axle_count": vehicle.axle_count,
                    "make_seen": vehicle.make,
                    "model_seen": vehicle.model,
                }
            )
            read_id += 1
    assert len(plate_reads) == TARGET_READS

    owners: list[JsonDict] = []
    seen_owners: set[int] = set()
    for vehicle in sorted(vehicles, key=lambda item: item.owner_id):
        if vehicle.owner_id in seen_owners:
            continue
        seen_owners.add(vehicle.owner_id)
        owners.append(
            {
                "owner_id": vehicle.owner_id,
                "owner_full_name": vehicle.full_name,
                "father_name": vehicle.father_name,
                "address_line": vehicle.address_line,
                "city": vehicle.city,
                "state": vehicle.state,
                "pincode": vehicle.pincode,
                "mobile": vehicle.mobile,
            }
        )
    assert len(owners) == RTO_OWNERS

    registrations: list[JsonDict] = []
    fitness: list[JsonDict] = []
    for vehicle in sorted(vehicles, key=lambda item: item.canon):
        mark = vehicle.plate.hyphenated
        registrations.append(
            {
                "registration_mark": mark,
                "chassis_no": f"CH{vehicle.canon}",
                "engine_no": f"EN{vehicle.canon}",
                "owner_id": vehicle.owner_id,
                "make": vehicle.make,
                "model": vehicle.model,
                "variant": vehicle.variant,
                "fuel": vehicle.fuel,
                "vehicle_class": vehicle.vehicle_class,
                "registered_on": vehicle.registered_on.isoformat(),
                "rto_code": vehicle.rto_code,
                "colour": vehicle.colour,
            }
        )
        fitness.append(
            {
                "registration_mark": mark,
                "fitness_valid_upto": (ASOF + timedelta(days=180)).isoformat(),
                "puc_valid_upto": (ASOF + timedelta(days=90)).isoformat(),
            }
        )

    hypo_must = lookup[FIXTURE_STOLEN_UNRECOVERED]
    hypo_pool = [v for v in vehicles if v.canon != hypo_must.canon]
    hypo_pick = [hypo_must, *rng.sample(hypo_pool, HYPOTHECATIONS - 1)]
    hypothecation: list[JsonDict] = [
        {
            "registration_mark": v.plate.hyphenated,
            "financier_name": rng.choice(
                ("Zetqor Finance", "Pelvun Capital", "Fixture Fincap")
            ),
            "hp_active": v.canon == FIXTURE_STOLEN_UNRECOVERED or i < 50,
        }
        for i, v in enumerate(sorted(hypo_pick, key=lambda item: item.canon))
    ]

    stolen_u = [v for v in vehicles if v.standing == "stolen_unrecovered"]
    stolen_r = [v for v in vehicles if v.standing == "stolen_recovered"]
    assert len(stolen_u) + len(stolen_r) == THEFT_REPORTS
    theft_reports: list[dict[str, str]] = []
    fir_n = 1
    stations = ("Fixture Nagar PS", "Cohort Road PS", "Seednagar PS")
    for vehicle in stolen_u + stolen_r:
        reported = WINDOW_START + timedelta(days=10)
        theft_reports.append(
            {
                "fir_no": f"FIR/ZZ/2026/{fir_n:06d}",
                "veh_reg_num": vehicle.plate.lower,
                "reported_on": reported.strftime("%Y/%m/%d"),
                "police_station": stations[fir_n % len(stations)],
                "district": vehicle.city,
                "recovery_status": (
                    "NOT_RECOVERED" if vehicle.standing == "stolen_unrecovered" else "RECOVERED"
                ),
            }
        )
        fir_n += 1
    theft_reports.sort(key=lambda row: row["fir_no"])

    scrapped = [v for v in vehicles if v.standing == "scrapped_still_sighted"]
    silent_rows = [v for v in vehicles if v.silent_scrap]
    assert len(scrapped) + len(silent_rows) == SCRAPPAGE_ROWS
    scrappage: list[dict[str, str]] = []
    cert_n = 1
    scrap_on = WINDOW_START + timedelta(days=20)
    for vehicle in scrapped + silent_rows:
        scrappage.append(
            {
                "cert_no": f"SCR/ZZ/2026/{cert_n:06d}",
                "veh_reg_num": vehicle.plate.lower,
                "scrapped_on": scrap_on.strftime("%Y/%m/%d"),
                "facility_code": "ZZSCR1",
                "facility_name": "Fixture Authorised Scrap Yard",
                "hulk_weight_kg": f"{round(rng.uniform(800.0, 1600.0), 1)}",
            }
        )
        cert_n += 1
    scrappage.sort(key=lambda row: row["cert_no"])

    case_sources = (
        [lookup[FIXTURE_SCRAPPED_STILL_SIGHTED]]
        + [lookup[FIXTURE_STOLEN_UNRECOVERED]]
        + [lookup[FIXTURE_STOLEN_RECOVERED]]
        + [lookup[FIXTURE_NEVER_INSURED]]
        + [lookup[FIXTURE_EXPIRED_LT_30]]
        + [
            v
            for v in vehicles
            if v.standing
            in {
                "never_insured",
                "stolen_unrecovered",
                "stolen_recovered",
                "scrapped_still_sighted",
                "expired_lt_30_days",
                "expired_gt_1_year",
            }
            and v.canon
            not in {
                FIXTURE_SCRAPPED_STILL_SIGHTED,
                FIXTURE_STOLEN_UNRECOVERED,
                FIXTURE_STOLEN_RECOVERED,
                FIXTURE_NEVER_INSURED,
                FIXTURE_EXPIRED_LT_30,
            }
        ]
    )
    # Preserve order uniqueness.
    seen_cases: list[Vehicle] = []
    seen_canons: set[str] = set()
    for vehicle in case_sources:
        if vehicle.canon in seen_canons:
            continue
        seen_canons.add(vehicle.canon)
        seen_cases.append(vehicle)
    case_vehicles = seen_cases[:MORTH_CASES]
    assert len(case_vehicles) == MORTH_CASES

    category_for = {
        "scrapped_still_sighted": "SCRAPPED_ON_ROAD",
        "stolen_unrecovered": "STOLEN",
        "stolen_recovered": "STOLEN",
        "never_insured": "UNINSURED",
        "expired_lt_30_days": "UNINSURED",
        "expired_gt_1_year": "UNINSURED",
    }
    enforcement: list[JsonDict] = []
    for i, vehicle in enumerate(case_vehicles, start=1):
        category = category_for[vehicle.standing]
        status = "CLOSED" if vehicle.standing == "stolen_recovered" else "OPEN"
        if vehicle.standing == "expired_gt_1_year":
            status = "UNDER_REVIEW"
        opened = WINDOW_START + timedelta(days=min(i, SIGHTING_DAYS - 1))
        enforcement.append(
            {
                "case_ref": f"MORTH/2026/{i:06d}",
                "vehicle_id": vehicle.plate.compact,
                "opened_on": opened.strftime("%d/%m/%Y"),
                "category": category,
                "severity": "HIGH" if category in {"STOLEN", "SCRAPPED_ON_ROAD"} else "MEDIUM",
                "status": status,
                "reported_by": {
                    "first_name": vehicle.first_name,
                    "last_name": vehicle.last_name,
                },
                "evidence_bundle": {
                    "note": "seeded synthetic bundle",
                    "source_hint": "anpr" if not vehicle.no_anpr else "rto",
                },
            }
        )

    challans: list[JsonDict] = []
    for i, vehicle in enumerate(case_vehicles[:CHALLANS], start=1):
        issued = WINDOW_START + timedelta(days=min(i + 3, SIGHTING_DAYS - 1))
        challans.append(
            {
                "challan_no": f"CHL-ZZ-2026-{i:06d}",
                "vehicle_id": vehicle.plate.compact,
                "issued_on": issued.strftime("%d/%m/%Y"),
                "section": "IMV-196",
                "amount_inr": 2000,
                "paid": False,
            }
        )

    def cohort_plates(name: str) -> list[str]:
        if name == "sighted_not_in_rto":
            return [v.canon for v in unregistered]
        if name == "ocr_corrupted":
            return sorted(v.canon for v in vehicles if v.ocr_subs)
        if name == "insured_no_anpr":
            return sorted(
                v.canon
                for v in vehicles
                if v.no_anpr and v.standing != "never_insured"
            )
        if name == "owner_with_two_vehicles":
            return []
        return sorted(v.canon for v in vehicles if v.standing == name)

    dual: list[JsonDict] = []
    for oid in range(1, DUAL_OWNERS + 1):
        group = sorted(by_owner[oid], key=lambda item: item.canon)
        dual.append({"owner_id": oid, "plates": [v.canon for v in group]})

    h_vehicle = lookup[FIXTURE_SCRAPPED_STILL_SIGHTED]
    heterogeneity = {
        "H1": {
            "canon": h_vehicle.canon,
            "note": "five names for the shared key across five sources",
        },
        "H2": {
            "canon": h_vehicle.canon,
            "formats": {
                "anpr": h_vehicle.plate.spaced,
                "insurance": h_vehicle.plate.compact,
                "rto": h_vehicle.plate.hyphenated,
                "theft": h_vehicle.plate.lower,
                "morth": h_vehicle.plate.compact,
            },
        },
        "H3": {
            "canon": h_vehicle.canon,
            "note": (
                "four date spellings: ISO timestamp, DD-MM-YYYY, YYYY/MM/DD, "
                "DD/MM/YYYY, plus rto DATE"
            ),
        },
        "H4": {
            "canon": h_vehicle.canon,
            "rto_owner_full_name": h_vehicle.full_name,
            "morth_reported_by": {
                "first_name": h_vehicle.first_name,
                "last_name": h_vehicle.last_name,
            },
        },
        "H5": {
            "canon": FIXTURE_STOLEN_UNRECOVERED,
            "note": "puc, fir and hp on one vehicle",
        },
        "H6": {
            "canon": FIXTURE_STOLEN_RECOVERED,
            "note": "pol_status A, recovery_status RECOVERED, morth status CLOSED",
        },
        "H7": {
            "canon": FIXTURE_CLEAN_INSURED,
            "note": "insurance validity is derived; no source stores is_insured",
        },
        "H8": {
            "canon": h_vehicle.canon,
            "note": "morth nested JSON document with reported_by and evidence_bundle",
        },
        "H9": {
            "canon": h_vehicle.canon,
            "note": "theft emits CSV; every value is text",
        },
        "H10": {
            "never_insured": FIXTURE_NEVER_INSURED,
            "sighted_not_in_rto": FIXTURE_SIGHTED_NOT_IN_RTO,
        },
        "H11": {
            "overlapping_policies": FIXTURE_OVERLAPPING_POLICIES,
            "scrapped_still_sighted": FIXTURE_SCRAPPED_STILL_SIGHTED,
        },
        "H12": {
            "canon": FIXTURE_OCR_CORRUPTED,
            "substitutions": 1,
        },
        "H13": {
            "canon": FIXTURE_STOLEN_RECOVERED,
            "note": "three columns named status, none equivalent",
        },
    }

    cohorts: JsonDict = {name: cohort_plates(name) for name in COHORT_SIZES}
    cohorts["sighted_not_in_rto"] = cohort_plates("sighted_not_in_rto")
    cohorts["ocr_corrupted"] = cohort_plates("ocr_corrupted")
    cohorts["insured_no_anpr"] = cohort_plates("insured_no_anpr")
    cohorts["owner_with_two_vehicles"] = dual

    insured_regns = {str(p["vehicle_regn"]) for p in policies}
    fixtures: JsonDict = {
        "seed": SEED,
        "asof": ASOF.isoformat(),
        "reserved_test_block": {
            "state_code": RESERVED_STATE,
            "pattern": RESERVED_PATTERN,
            "note": (
                "ZZ is not a MoRTH-issued state or UT code. "
                "Format matches §4.6: state, RTO, series, number."
            ),
        },
        "cohorts": cohorts,
        "heterogeneity": heterogeneity,
        "verdicts": {
            "INSURED": FIXTURE_CLEAN_INSURED,
            "EXPIRED": FIXTURE_EXPIRED_LT_30,
            "NOT_COVERED": {
                "cancelled_only": FIXTURE_CANCELLED_ONLY,
                "future_only": FIXTURE_FUTURE_ONLY,
            },
            "UNINSURED": FIXTURE_NEVER_INSURED,
            "STOLEN_OR_SCRAPPED": FIXTURE_STOLEN_UNRECOVERED,
            "INSUFFICIENT_EVIDENCE": {
                "canon": FIXTURE_INSUFFICIENT_EVIDENCE,
                "reason": (
                    "identity UNRESOLVED: four OCR substitutions on the only "
                    "damaged read, confusion-aware distance 1.2"
                ),
            },
            "recovered_theft_must_not_override": FIXTURE_STOLEN_RECOVERED,
        },
        "counts": {
            "rto": {
                "registration": len(registrations),
                "owner": len(owners),
                "fitness": len(fitness),
                "hypothecation": len(hypothecation),
            },
            "insurance": {
                "policy": len(policies),
                "insurer": len(insurers),
                "claim": len(claim_rows),
                "vehicles": len(insured_regns),
            },
            "anpr": {
                "plate_reads": len(plate_reads),
                "cameras": len(cameras),
                "observed_vehicle": len(observed),
            },
            "theft": {
                "theft_report": len(theft_reports),
                "scrappage": len(scrappage),
            },
            "morth": {
                "enforcement_case": len(enforcement),
                "challan": len(challans),
            },
        },
    }

    corpus = Corpus(
        cameras=cameras,
        plate_reads=plate_reads,
        observed_vehicle=observed,
        insurers=insurers,
        policies=_sort_dicts(policies, "policy_no"),
        claims=_sort_dicts(claim_rows, "claim_id"),
        owners=owners,
        registrations=registrations,
        fitness=fitness,
        hypothecation=_sort_dicts(hypothecation, "registration_mark"),
        theft_reports=theft_reports,
        scrappage=scrappage,
        enforcement_cases=enforcement,
        challans=challans,
        fixtures=fixtures,
        vehicles=vehicles + unregistered,
        image_truth=image_truth,
    )
    # Part C: extension tables from an independent stream. Never touches `rng` above, so
    # every Part A value is exactly what it was before these tables existed.
    corpus.context = build_context_corpus(corpus)
    fixtures["context_counts"] = corpus.context.counts()
    corpus.documents = build_documents(corpus)
    fixtures["document_count"] = len(corpus.documents)
    return corpus


def emit_corpus(out: Path, seed: int = SEED) -> JsonDict:
    """Write five independent per-source datasets and fixtures.json under `out`."""
    corpus = generate_corpus(seed)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    anpr = out / "anpr"
    _dump_json(anpr / "cameras.json", corpus.cameras)
    _dump_json(anpr / "plate_reads.json", corpus.plate_reads)
    _dump_json(anpr / "observed_vehicle.json", corpus.observed_vehicle)

    insurance = out / "insurance"
    _dump_json(insurance / "insurer.json", corpus.insurers)
    _dump_json(insurance / "policy.json", corpus.policies)
    _dump_json(insurance / "claim.json", corpus.claims)

    rto = out / "rto"
    _dump_json(rto / "owner.json", corpus.owners)
    _dump_json(rto / "registration.json", corpus.registrations)
    _dump_json(rto / "fitness.json", corpus.fitness)
    _dump_json(rto / "hypothecation.json", corpus.hypothecation)

    theft = out / "theft"
    _dump_csv(
        theft / "theft_report.csv",
        corpus.theft_reports,
        (
            "fir_no",
            "veh_reg_num",
            "reported_on",
            "police_station",
            "district",
            "recovery_status",
        ),
    )
    _dump_csv(
        theft / "scrappage.csv",
        corpus.scrappage,
        (
            "cert_no",
            "veh_reg_num",
            "scrapped_on",
            "facility_code",
            "facility_name",
            "hulk_weight_kg",
        ),
    )

    morth = out / "morth"
    for case in corpus.enforcement_cases:
        slug = str(case["case_ref"]).replace("/", "-")
        _dump_json(morth / "enforcement_case" / f"{slug}.json", case)
    for challan in corpus.challans:
        _dump_json(morth / "challan" / f"{challan['challan_no']}.json", challan)

    _emit_context(out, corpus)
    for document in corpus.documents:
        _dump_json(out / "documents" / f"{document['doc_id']}.json", document)

    _dump_json(out / "fixtures.json", corpus.fixtures)
    return corpus.fixtures


def emit_documents(out: Path, seed: int = SEED) -> int:
    """Write only the Part C unstructured documents under `out` (the mediator host's slice).

    The document repository belongs to the host that runs the mediator, which holds none of
    the registries' rows. This emits exactly the documents — a pure function of the seed — and
    nothing else, so that host never receives another registry's data.
    """
    corpus = generate_corpus(seed)
    if out.exists():
        shutil.rmtree(out)
    for document in corpus.documents:
        _dump_json(out / f"{document['doc_id']}.json", document)
    return len(corpus.documents)


def _emit_context(out: Path, corpus: Corpus) -> None:
    """Part C extension relations, one file per relation beside its Part A siblings."""
    ctx = corpus.context
    _dump_json(out / "anpr" / "speed_violation.json", ctx.speed_violation)
    _dump_json(out / "anpr" / "violation_notice.json", ctx.violation_notice)
    _dump_json(out / "insurance" / "surveyor.json", ctx.surveyor)
    _dump_json(out / "insurance" / "claim_assessment.json", ctx.claim_assessment)
    _dump_json(out / "rto" / "ownership_transfer.json", ctx.ownership_transfer)
    _dump_csv(
        out / "theft" / "theft_investigation.csv",
        ctx.theft_investigation,
        (
            "investigation_id",
            "fir_no",
            "investigating_officer",
            "stage",
            "last_update_on",
            "summary",
        ),
    )
    _dump_csv(
        out / "theft" / "recovery_event.csv",
        ctx.recovery_event,
        ("recovery_id", "fir_no", "recovered_on", "recovery_location", "vehicle_condition"),
    )
    _dump_csv(
        out / "theft" / "scrap_inspection.csv",
        ctx.scrap_inspection,
        ("inspection_id", "cert_no", "inspector_name", "inspected_on", "outcome", "notes"),
    )
    morth = out / "morth"
    for officer in ctx.officer:
        _dump_json(morth / "officer" / f"{officer['officer_id']}.json", officer)
    for action in ctx.case_action:
        _dump_json(morth / "case_action" / f"{action['action_id']}.json", action)
    for payment in ctx.challan_payment:
        _dump_json(morth / "challan_payment" / f"{payment['receipt_no']}.json", payment)


def scale_line(fixtures: JsonDict) -> str:
    """One-line scale summary for `bin/setu seed` and the CLI."""
    counts = fixtures["counts"]
    assert isinstance(counts, dict)
    rto = counts["rto"]
    insurance = counts["insurance"]
    anpr = counts["anpr"]
    assert isinstance(rto, dict)
    assert isinstance(insurance, dict)
    assert isinstance(anpr, dict)
    return (
        f"rto={rto['registration']} "
        f"policies={insurance['policy']} "
        f"reads={anpr['plate_reads']}"
    )
