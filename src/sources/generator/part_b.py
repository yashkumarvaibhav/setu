"""Deterministic B§7 data. Offline truth is emitted ONLY by an explicit offline command.

No wrapper, matcher, mediator or cleansing request imports this module. The generator
creates native slices, never opens stores, and never puts labels in those slices.
Part A allocation and RNG stream remain independent.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from random import Random
from typing import Any

from .build import generate_corpus
from .plates import Plate

SEED = 65660
VERSION = "part-b-v1"
COHORT_SIZES = dict.fromkeys(
    (
        "clean",
        "ocr_substitution",
        "prefix_damage",
        "insertion",
        "deletion",
        "transposition",
        "separators",
        "model_colour",
        "combined",
        "context_missing_conflict",
        "close_negative",
        "orphan",
    ),
    8,
) | {"cornerstone": 2}
FIXTURE_B_OCR_SUBSTITUTION = "ZZ0ABA0060"


@dataclass
class PartBCorpus:
    datasets: dict[str, dict[str, list[dict[str, Any]]]]
    truth: dict[str, Any]


def _distance(a: str, b: str) -> int:
    """Allocation guard only, ordinary Levenshtein; no matcher method selection."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def _allocate(rng: Random, used: list[str]) -> str:
    while True:
        plate = (
            "ZZ"
            + str(rng.randrange(10))
            + "".join(rng.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=3))
            + f"{rng.randrange(1, 10000):04d}"
        )
        if all(_distance(plate, old) >= 4 for old in used):
            used.append(plate)
            return plate


def _token(source: str, index: int, seed: int) -> str:
    # Native identifiers are opaque and source-specific, never a cross-source truth key.
    return hashlib.sha256(f"{seed}:{source}:{index}".encode()).hexdigest()[:14].upper()


def _plate_noise(plate: str, cohort: str, index: int, source: str) -> str:
    if cohort == "ocr_substitution":
        positions = [i for i, c in enumerate(plate) if c in "01258BOSIZ"]
        i = positions[index % len(positions)]
        # 8/B must change too (unlike an identity translation).
        table = str.maketrans(
            {
                "0": "O",
                "1": "I",
                "2": "Z",
                "5": "S",
                "8": "B",
                "B": "8",
                "O": "0",
                "S": "5",
                "I": "1",
                "Z": "2",
            }
        )
        return plate[:i] + plate[i].translate(table) + plate[i + 1 :]
    if cohort == "prefix_damage":
        return ("2Z" if source == "anpr" else "XZ") + plate[2:]
    if cohort == "insertion":
        return plate[:5] + "X" + plate[5:]
    if cohort == "deletion":
        return plate[:4] + plate[5:]
    if cohort == "transposition":
        i = next(i for i in range(2, len(plate) - 1) if plate[i] != plate[i + 1])
        return plate[:i] + plate[i + 1] + plate[i] + plate[i + 2 :]
    if cohort == "combined":
        return "XZ" + plate[2:5] + "Q" + plate[5:]
    if cohort == "orphan":
        return plate[:-1] + ("X" if plate[-1] != "X" else "Y")
    return plate


def _spelling(plate: str, source: str) -> str:
    if source == "rto":
        return Plate(plate).hyphenated
    if source == "anpr":
        return f"{plate[:2]} {plate[2:4]} {plate[4:6]} {plate[6:]}"
    return plate.lower() if source == "theft" else plate


def generate_part_b(seed: int = SEED) -> PartBCorpus:
    rng = Random(seed)
    baseline = generate_corpus()
    used = [v.canon for v in baseline.vehicles] + [FIXTURE_B_OCR_SUBSTITUTION]
    datasets: dict[str, dict[str, list[dict[str, Any]]]] = {
        "anpr": {"cameras": [], "plate_reads": [], "observed_vehicle": []},
        "rto": {"owner": [], "registration": [], "fitness": [], "hypothecation": []},
        "insurance": {"insurer": [], "policy": [], "claim": []},
        "theft": {"theft_report": [], "scrappage": []},
        "morth": {"enforcement_case": [], "challan": []},
    }
    truth: dict[str, Any] = {
        "version": VERSION,
        "seed": seed,
        "parameters": {
            "minimum_edit_separation": 4,
            "reads_per_entity": 2,
            "duplicate_clean_reads": 8,
            "split_unit": "vehicle",
            "pinned_baseline_neighbour_exception": FIXTURE_B_OCR_SUBSTITUTION,
        },
        "fixtures": {},
        "entities": [],
        "hard_negatives": [],
        "no_match": [],
    }
    cameras = datasets["anpr"]["cameras"]
    camera = "CAM-" + _token("camera", 0, seed)
    cameras.append(
        {
            "camera_id": camera,
            "location_name": "Synthetic B test road",
            "latitude": 21.5,
            "longitude": 78.5,
            "highway_code": "NH-ZZ-B",
            "jurisdiction": "ZZ",
        }
    )
    insurer = "BTEST"
    datasets["insurance"]["insurer"].append(
        {
            "insurer_code": insurer,
            "insurer_name": "Synthetic B Cover",
            "irdai_licence": "IRDAN-ZZ-B",
        }
    )
    index = 0
    previous: dict[str, Any] | None = None
    for cohort, size in COHORT_SIZES.items():
        for member in range(size):
            index += 1
            fixture = f"FIXTURE_B_{cohort.upper()}_{member + 1:02d}"
            if cohort == "ocr_substitution" and member == 0:
                plate = FIXTURE_B_OCR_SUBSTITUTION
                fixture = "FIXTURE_B_OCR_SUBSTITUTION"
            elif cohort == "close_negative" and member % 2:
                assert previous is not None
                base = previous["clean"]["plate"]
                # Plant exactly one close different identity, with conflicting context.
                plate = base[:-1] + str((int(base[-1]) + 1) % 10)
                used.append(plate)
            else:
                plate = _allocate(rng, used)
            make = "TESTMAKE"
            model = "TEST MODEL"
            colour = "BLUE"
            body = "SEDAN"
            if cohort == "cornerstone":
                make = "TESTMAKE_A" if member == 0 else "TESTMAKE_B"
                model = "GRAND TOURER" if member == 0 else "GRAN TOURISMO"
                fixture = "FIXTURE_B_GT_A" if member == 0 else "FIXTURE_B_GT_B"
            elif cohort == "close_negative" and member % 2:
                make, model, colour, body = "OTHERMAKE", "OTHER MODEL", "RED", "SUV"
            # Keep the paired hard negatives in the same split to avoid near-copy leakage.
            split = "validation" if member < size // 2 or cohort == "cornerstone" else "test"
            entity: dict[str, Any] = {
                "id": f"vehicle-{index:03d}",
                "fixture": fixture,
                "cohort": cohort,
                "split": split,
                "clean": {
                    "plate": plate,
                    "make": make,
                    "model": model,
                    "colour": colour,
                    "body": body,
                },
                "records": [],
            }
            truth["fixtures"][fixture] = entity["id"]
            truth["entities"].append(entity)
            if cohort == "close_negative" and member % 2:
                assert previous is not None
                truth["hard_negatives"].append([previous["id"], entity["id"]])
            previous = entity

            def record(
                source: str,
                relation: str,
                key: dict[str, Any],
                row: dict[str, Any],
                expected: dict[str, Any],
                *,
                _entity: dict[str, Any] = entity,
                _cohort: str = cohort,
            ) -> None:
                datasets[source][relation].append(row)
                recorded = {k: row[k] for k in expected}
                noise = {
                    k: (_cohort if _cohort not in {"clean", "close_negative"} else "format")
                    for k in expected
                    if expected[k] != row[k]
                }
                _entity["records"].append(
                    {
                        "source": source,
                        "relation": relation,
                        "key": key,
                        "expected": expected,
                        "recorded": recorded,
                        "noise": noise,
                    }
                )

            if cohort != "orphan":
                owner = 800000 + index
                datasets["rto"]["owner"].append(
                    {
                        "owner_id": owner,
                        "owner_full_name": f"Synthetic B Owner {index}",
                        "father_name": None,
                        "address_line": "B Fixture Lane",
                        "city": "Cohortpur",
                        "state": "Zed Pradesh",
                        "pincode": "000001",
                        "mobile": None,
                    }
                )
                mark = _spelling(plate, "rto")
                row = {
                    "registration_mark": mark,
                    "chassis_no": "CH" + _token("chassis", index, seed),
                    "engine_no": "EN" + _token("engine", index, seed),
                    "owner_id": owner,
                    "make": make,
                    "model": model,
                    "colour": colour,
                    "variant": "TEST",
                    "fuel": "PETROL",
                    "vehicle_class": "LMV",
                    "registered_on": "2026-01-02",
                    "rto_code": "ZZ" + plate[2:4],
                }
                if cohort in {"model_colour", "combined"}:
                    row.update(model="TSET MODEL", colour="BULE")
                record(
                    "rto",
                    "registration",
                    {"registration_mark": mark},
                    row,
                    {"registration_mark": mark, "make": make, "model": model, "colour": colour},
                )
                datasets["rto"]["fitness"].append(
                    {
                        "registration_mark": mark,
                        "fitness_valid_upto": "2027-01-02",
                        "puc_valid_upto": "2027-01-02",
                    }
                )
            for variant in range(3 if cohort == "clean" else 2):
                read = (
                    900060
                    if fixture == "FIXTURE_B_OCR_SUBSTITUTION" and variant == 0
                    else (1000000 + int(_token("read", index * 3 + variant, seed), 16) % 100000000)
                )
                clean_plate = _spelling(plate, "anpr")
                raw = _plate_noise(plate, cohort, member, "anpr")
                raw = _spelling(raw, "anpr")
                if cohort == "separators":
                    raw = f"{plate[:2].lower()}.{plate[2:6]} / {plate[6:]}"
                if fixture == "FIXTURE_B_OCR_SUBSTITUTION" and variant == 0:
                    clean_plate, raw = plate, "ZZOABA006O"
                record(
                    "anpr",
                    "plate_reads",
                    {"read_id": read},
                    {
                        "read_id": read,
                        "plate_text": raw,
                        "ocr_confidence": 0.71,
                        "camera_id": camera,
                        "captured_at": f"2026-09-03T12:{index % 60:02d}:{variant:02d}Z",
                        "lane_no": 1,
                        "speed_kmph": 45.0,
                        "image_ref": None,
                    },
                    {"plate_text": clean_plate},
                )
                context = {
                    "read_id": read,
                    "body_type": body,
                    "colour_seen": colour,
                    "axle_count": 2,
                    "make_seen": make,
                    "model_seen": model,
                }
                if cohort in {"model_colour", "combined", "ocr_substitution"}:
                    context.update(model_seen="TST MODEL", colour_seen="BLU")
                if cohort == "cornerstone":
                    context["model_seen"] = "GT"
                if cohort == "context_missing_conflict":
                    if member % 2:
                        context.update(
                            make_seen="OTHERMAKE",
                            model_seen="OTHER MODEL",
                            colour_seen="RED",
                            body_type="SUV",
                        )
                    else:
                        context.update(
                            make_seen=None, model_seen=None, colour_seen=None, body_type=None
                        )
                record(
                    "anpr",
                    "observed_vehicle",
                    {"read_id": read},
                    context,
                    {
                        "make_seen": make,
                        "model_seen": model,
                        "colour_seen": colour,
                        "body_type": body,
                    },
                )
            policy = "PB-" + _token("policy", index, seed)
            raw = _plate_noise(plate, cohort, member + 1, "insurance")
            record(
                "insurance",
                "policy",
                {"policy_no": policy},
                {
                    "policy_no": policy,
                    "vehicle_regn": raw,
                    "insurer_code": insurer,
                    "cover_type": "COMPREHENSIVE",
                    "start_dt": "01-01-2026",
                    "end_dt": "31-12-2026",
                    "premium_inr": "1000.00",
                    "pol_status": "A",
                },
                {"vehicle_regn": plate},
            )
            for relation in ("theft_report", "scrappage"):
                raw = _plate_noise(plate, cohort, member + 2, "theft").lower()
                if cohort == "separators":
                    raw = plate[:4].lower() + " " + plate[4:].lower()
                token = _token(relation, index, seed)
                if relation == "theft_report":
                    key = {"fir_no": "FIR-B-" + token}
                    row = dict(
                        **key,
                        veh_reg_num=raw,
                        reported_on="2026/08/01",
                        police_station="Synthetic B PS",
                        district="Cohortpur",
                        recovery_status="RECOVERED",
                    )
                else:
                    key = {"cert_no": "SCR-B-" + token}
                    row = dict(
                        **key,
                        veh_reg_num=raw,
                        scrapped_on="2026/08/01",
                        facility_code="BTEST",
                        facility_name="Synthetic B Facility",
                        hulk_weight_kg="850.0",
                    )
                record("theft", relation, key, row, {"veh_reg_num": plate.lower()})
            for relation in ("enforcement_case", "challan"):
                raw = _plate_noise(plate, cohort, member + 3, "morth")
                if cohort == "separators":
                    raw = plate[:4] + "-" + plate[4:]
                token = _token(relation, index, seed)
                if relation == "enforcement_case":
                    key = {"case_ref": f"MORTH/2026/{800000 + int(token, 16) % 100000:06d}"}
                    row = dict(
                        **key,
                        vehicle_id=raw,
                        opened_on="01/08/2026",
                        category="DOCUMENT_SUSPICION",
                        severity="LOW",
                        status="CLOSED",
                        reported_by={"first_name": "Synthetic", "last_name": "Operator"},
                        evidence_bundle={},
                    )
                else:
                    key = {"challan_no": "CH-B-" + token}
                    row = dict(
                        **key,
                        vehicle_id=raw,
                        issued_on="01/08/2026",
                        section="TEST",
                        amount_inr=100.0,
                        paid=True,
                    )
                record("morth", relation, key, row, {"vehicle_id": plate})
    for i in range(8):
        plate = _allocate(rng, used)
        truth["no_match"].append(
            {"query": plate, "expected_entities": [], "split": "validation" if i < 4 else "test"}
        )
    return PartBCorpus(datasets, truth)


def corpus_hash(datasets: object) -> str:
    return hashlib.sha256(
        json.dumps(datasets, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
