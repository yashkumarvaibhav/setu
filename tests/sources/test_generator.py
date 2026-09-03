"""Synthetic corpus generator (`SETU-0005`, `§6`, `§4.6`, `§5`, `§14.1`).

The verify command for this task names this file, so what is asserted here is
what the generator is taken to promise. Tests pin named fixtures, not row
counts of convenience: a failure should say which cohort or H-row broke.
"""

from __future__ import annotations

import ast
import csv
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from sources.generator import (
    ASOF,
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_FUTURE_ONLY,
    FIXTURE_INSUFFICIENT_EVIDENCE,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OCR_CORRUPTED,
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
    Plate,
    emit_corpus,
)
from sources.generator.catalog import (
    COHORT_SIZES,
    INSURED_VEHICLES,
    OCR_READS,
    RESERVED_PATTERN,
    RTO_OWNERS,
    RTO_VEHICLES,
    SCRAPPAGE_ROWS,
    SIGHTED_NOT_IN_RTO,
    TARGET_POLICIES,
    TARGET_READS,
    THEFT_REPORTS,
)

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
SOURCE_IDS = frozenset({"anpr", "insurance", "rto", "theft", "morth"})
RESERVED = re.compile(RESERVED_PATTERN)
NAME_RE = re.compile(r"^[A-Z][a-z]{5,12} [A-Z][a-z]{5,12}$")
MOBILE_RE = re.compile(r"^500\d{7}$")
FAMOUS = (
    "Ambani",
    "Gandhi",
    "Modi",
    "Mukesh",
    "Mumbai",
    "Delhi",
    "Sharma",
    "9876543210",
)


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    emit_corpus(out)
    return out


@pytest.fixture(scope="module")
def fixtures(corpus_dir: Path) -> dict[str, Any]:
    return json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _cohort_plates(fixtures: dict[str, Any], name: str) -> list[str]:
    members = fixtures["cohorts"][name]
    if name == "owner_with_two_vehicles":
        plates: list[str] = []
        for entry in members:
            plates.extend(entry["plates"])
        return plates
    return list(members)


def _policies_for(corpus_dir: Path, canon: str) -> list[dict[str, Any]]:
    plate = Plate(canon).compact
    rows = _load_json(corpus_dir / "insurance" / "policy.json")
    return [row for row in rows if row["vehicle_regn"] == plate]


def test_two_runs_are_byte_identical(tmp_path: Path) -> None:
    first = tmp_path / "a"
    second = tmp_path / "b"
    emit_corpus(first)
    emit_corpus(second)
    files_a = {p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()}
    files_b = {p.relative_to(second): p.read_bytes() for p in second.rglob("*") if p.is_file()}
    assert files_a.keys() == files_b.keys()
    for rel in files_a:
        assert files_a[rel] == files_b[rel], f"mismatch at {rel}"


def test_seed_is_the_committed_constant(fixtures: dict[str, Any]) -> None:
    assert fixtures["seed"] == SEED == 65601
    assert fixtures["asof"] == ASOF.isoformat()


def test_every_section_62_cohort_is_named(fixtures: dict[str, Any]) -> None:
    for name in SECTION_6_2_COHORTS:
        assert name in fixtures["cohorts"], name
        assert _cohort_plates(fixtures, name), name


def test_exclusive_cohort_sizes_match_section_62(fixtures: dict[str, Any]) -> None:
    for name, size in COHORT_SIZES.items():
        assert len(fixtures["cohorts"][name]) == size, name


def test_overlay_cohort_sizes(fixtures: dict[str, Any]) -> None:
    assert len(fixtures["cohorts"]["ocr_corrupted"]) == OCR_READS
    assert len(fixtures["cohorts"]["sighted_not_in_rto"]) == SIGHTED_NOT_IN_RTO
    assert len(fixtures["cohorts"]["insured_no_anpr"]) == 90
    assert len(fixtures["cohorts"]["owner_with_two_vehicles"]) == 20


def test_every_heterogeneity_row_has_a_named_vehicle(fixtures: dict[str, Any]) -> None:
    for row in HETEROGENEITY_ROWS:
        assert row in fixtures["heterogeneity"], row
        entry = fixtures["heterogeneity"][row]
        blob = json.dumps(entry)
        assert re.search(r"ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}", blob), row


def test_six_verdicts_are_reachable(fixtures: dict[str, Any]) -> None:
    verdicts = fixtures["verdicts"]
    for name in VERDICTS:
        assert name in verdicts, name
    not_covered = verdicts["NOT_COVERED"]
    assert not_covered["cancelled_only"] == FIXTURE_CANCELLED_ONLY
    assert not_covered["future_only"] == FIXTURE_FUTURE_ONLY
    assert verdicts["recovered_theft_must_not_override"] == FIXTURE_STOLEN_RECOVERED
    assert verdicts["INSUFFICIENT_EVIDENCE"]["canon"] == FIXTURE_INSUFFICIENT_EVIDENCE


def test_named_fixtures_land_in_their_cohorts(fixtures: dict[str, Any]) -> None:
    assert FIXTURE_SCRAPPED_STILL_SIGHTED in fixtures["cohorts"]["scrapped_still_sighted"]
    assert FIXTURE_CLEAN_INSURED in fixtures["cohorts"]["clean_insured"]
    assert FIXTURE_NEVER_INSURED in fixtures["cohorts"]["never_insured"]
    assert FIXTURE_STOLEN_UNRECOVERED in fixtures["cohorts"]["stolen_unrecovered"]
    assert FIXTURE_STOLEN_RECOVERED in fixtures["cohorts"]["stolen_recovered"]
    assert FIXTURE_OCR_CORRUPTED in fixtures["cohorts"]["ocr_corrupted"]
    assert FIXTURE_SIGHTED_NOT_IN_RTO in fixtures["cohorts"]["sighted_not_in_rto"]
    dual = fixtures["cohorts"]["owner_with_two_vehicles"][0]
    assert dual["plates"] == sorted(
        [FIXTURE_OWNER_WITH_TWO_VEHICLES, FIXTURE_OWNER_WITH_TWO_VEHICLES_B]
    )


def test_scrapped_fixture_has_four_spellings_across_five_sources(corpus_dir: Path) -> None:
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    spellings = {plate.spaced, plate.compact, plate.hyphenated, plate.lower}
    assert len(spellings) == 4
    anpr = (corpus_dir / "anpr" / "plate_reads.json").read_text(encoding="utf-8")
    insurance = (corpus_dir / "insurance" / "policy.json").read_text(encoding="utf-8")
    rto = (corpus_dir / "rto" / "registration.json").read_text(encoding="utf-8")
    theft = (corpus_dir / "theft" / "scrappage.csv").read_text(encoding="utf-8")
    morth = "".join(p.read_text(encoding="utf-8") for p in (corpus_dir / "morth").rglob("*.json"))
    assert plate.spaced in anpr
    assert plate.compact in insurance
    assert plate.hyphenated in rto
    assert plate.lower in theft
    assert plate.compact in morth


def test_scale_matches_the_manifest(fixtures: dict[str, Any], corpus_dir: Path) -> None:
    counts = fixtures["counts"]
    assert counts["rto"]["registration"] == RTO_VEHICLES
    assert counts["rto"]["owner"] == RTO_OWNERS
    assert counts["insurance"]["policy"] == TARGET_POLICIES
    assert counts["insurance"]["vehicles"] == INSURED_VEHICLES
    assert counts["anpr"]["plate_reads"] == TARGET_READS
    assert counts["anpr"]["cameras"] == 12
    assert counts["theft"]["theft_report"] == THEFT_REPORTS
    assert counts["theft"]["scrappage"] == SCRAPPAGE_ROWS
    assert counts["morth"]["enforcement_case"] == 40
    assert len(_load_json(corpus_dir / "rto" / "registration.json")) == RTO_VEHICLES
    assert len(_load_json(corpus_dir / "rto" / "owner.json")) == RTO_OWNERS
    assert len(_load_json(corpus_dir / "insurance" / "policy.json")) == TARGET_POLICIES
    assert len(_load_json(corpus_dir / "anpr" / "plate_reads.json")) == TARGET_READS


def test_every_plate_is_in_the_reserved_block(corpus_dir: Path) -> None:
    for row in _load_json(corpus_dir / "rto" / "registration.json"):
        plate = Plate(row["registration_mark"].replace("-", ""))
        assert plate.hyphenated == row["registration_mark"]
        assert RESERVED.fullmatch(plate.canon)
    for row in _load_json(corpus_dir / "insurance" / "policy.json"):
        assert RESERVED.fullmatch(row["vehicle_regn"])
    for row in _load_json(corpus_dir / "anpr" / "plate_reads.json"):
        compact_form = row["plate_text"].replace(" ", "")
        # OCR-damaged reads may contain digits in the series; the reserved
        # *state* must still be ZZ and length must still be 10 alphanumerics.
        assert compact_form.startswith("ZZ")
        assert len(compact_form) == 10


def test_owners_and_mobiles_are_synthetic(corpus_dir: Path) -> None:
    for row in _load_json(corpus_dir / "rto" / "owner.json"):
        assert NAME_RE.fullmatch(row["owner_full_name"]), row["owner_full_name"]
        assert MOBILE_RE.fullmatch(row["mobile"]), row["mobile"]
        blob = json.dumps(row)
        for word in FAMOUS:
            assert word not in blob
        assert row["city"] in {
            "Cohortpur",
            "Fixturebad",
            "Seednagar",
            "Manifeston",
            "Synthetika",
        }
        assert row["state"] == "Zed Pradesh"


def test_anpr_plates_are_spaced_uppercase(corpus_dir: Path) -> None:
    spaced = re.compile(r"^ZZ [0-9A-Z]{2} [0-9A-Z]{2} [0-9A-Z]{4}$")
    for row in _load_json(corpus_dir / "anpr" / "plate_reads.json"):
        assert spaced.fullmatch(row["plate_text"]), row["plate_text"]
        assert row["captured_at"].endswith("Z")
        datetime.strptime(row["captured_at"], "%Y-%m-%dT%H:%M:%SZ")


def test_rto_plates_are_hyphenated_uppercase(corpus_dir: Path) -> None:
    hyphen = re.compile(r"^ZZ-[0-9][A-Z]-[A-Z]{2}-[0-9]{4}$")
    for row in _load_json(corpus_dir / "rto" / "registration.json"):
        assert hyphen.fullmatch(row["registration_mark"])
        date.fromisoformat(row["registered_on"])


def test_insurance_plates_are_compact_uppercase_and_dates_dmy(corpus_dir: Path) -> None:
    for row in _load_json(corpus_dir / "insurance" / "policy.json"):
        assert RESERVED.fullmatch(row["vehicle_regn"])
        datetime.strptime(row["start_dt"], "%d-%m-%Y")
        datetime.strptime(row["end_dt"], "%d-%m-%Y")
        assert row["pol_status"] in {"A", "L", "C", "X"}


def test_theft_is_csv_text_lowercase_plates_slash_dates(corpus_dir: Path) -> None:
    path = corpus_dir / "theft" / "theft_report.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == THEFT_REPORTS
    for row in rows:
        assert row["veh_reg_num"] == row["veh_reg_num"].lower()
        assert re.fullmatch(r"zz[0-9][a-z][a-z]{2}[0-9]{4}", row["veh_reg_num"])
        datetime.strptime(row["reported_on"], "%Y/%m/%d")
        assert row["recovery_status"] in {"NOT_RECOVERED", "RECOVERED", "PARTIAL"}


def test_morth_is_nested_json_with_split_names(corpus_dir: Path) -> None:
    cases = list((corpus_dir / "morth" / "enforcement_case").glob("*.json"))
    assert len(cases) == 40
    found_h4 = False
    for path in cases:
        doc = _load_json(path)
        assert set(doc["reported_by"]) == {"first_name", "last_name"}
        assert "evidence_bundle" in doc
        datetime.strptime(doc["opened_on"], "%d/%m/%Y")
        if doc["vehicle_id"] == FIXTURE_SCRAPPED_STILL_SIGHTED:
            found_h4 = True
            assert doc["reported_by"]["first_name"]
            assert doc["reported_by"]["last_name"]
            assert doc["category"] == "SCRAPPED_ON_ROAD"
    assert found_h4


def test_cancelled_policy_covers_asof_and_is_not_expired(corpus_dir: Path) -> None:
    policies = _policies_for(corpus_dir, FIXTURE_CANCELLED_ONLY)
    assert policies
    assert all(p["pol_status"] == "C" for p in policies)
    start = datetime.strptime(policies[0]["start_dt"], "%d-%m-%Y").date()
    end = datetime.strptime(policies[0]["end_dt"], "%d-%m-%Y").date()
    assert start <= ASOF <= end


def test_future_policy_has_not_started(corpus_dir: Path) -> None:
    policies = _policies_for(corpus_dir, FIXTURE_FUTURE_ONLY)
    assert len(policies) == 1
    start = datetime.strptime(policies[0]["start_dt"], "%d-%m-%Y").date()
    assert start > ASOF


def test_expired_lt_30_lapsed_before_asof(corpus_dir: Path) -> None:
    policies = _policies_for(corpus_dir, FIXTURE_EXPIRED_LT_30)
    assert policies
    end = datetime.strptime(policies[0]["end_dt"], "%d-%m-%Y").date()
    assert policies[0]["pol_status"] == "L"
    assert timedelta_days(ASOF, end) < 30
    assert end < ASOF


def timedelta_days(later: date, earlier: date) -> int:
    return (later - earlier).days


def test_never_insured_is_absent_from_insurance_and_present_in_rto(corpus_dir: Path) -> None:
    hyphen = Plate(FIXTURE_NEVER_INSURED).hyphenated
    compact = Plate(FIXTURE_NEVER_INSURED).compact
    rto_marks = {
        row["registration_mark"] for row in _load_json(corpus_dir / "rto" / "registration.json")
    }
    insured = {
        row["vehicle_regn"] for row in _load_json(corpus_dir / "insurance" / "policy.json")
    }
    assert hyphen in rto_marks
    assert compact not in insured


def test_sighted_not_in_rto_is_absent_from_rto(corpus_dir: Path) -> None:
    hyphen = Plate(FIXTURE_SIGHTED_NOT_IN_RTO).hyphenated
    spaced = Plate(FIXTURE_SIGHTED_NOT_IN_RTO).spaced
    rto_marks = {
        row["registration_mark"] for row in _load_json(corpus_dir / "rto" / "registration.json")
    }
    anpr = {row["plate_text"] for row in _load_json(corpus_dir / "anpr" / "plate_reads.json")}
    assert hyphen not in rto_marks
    assert spaced in anpr


def test_recovered_theft_has_active_cover(corpus_dir: Path) -> None:
    compact = Plate(FIXTURE_STOLEN_RECOVERED).compact
    lower = Plate(FIXTURE_STOLEN_RECOVERED).lower
    policies = _policies_for(corpus_dir, FIXTURE_STOLEN_RECOVERED)
    assert any(p["pol_status"] == "A" for p in policies)
    assert any(p["vehicle_regn"] == compact for p in policies)
    with (corpus_dir / "theft" / "theft_report.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    recovered = [r for r in rows if r["veh_reg_num"] == lower]
    assert recovered
    assert all(r["recovery_status"] == "RECOVERED" for r in recovered)


def test_unrecovered_theft_is_still_reported_open(corpus_dir: Path) -> None:
    lower = Plate(FIXTURE_STOLEN_UNRECOVERED).lower
    with (corpus_dir / "theft" / "theft_report.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    found = [r for r in rows if r["veh_reg_num"] == lower]
    assert found
    assert found[0]["recovery_status"] == "NOT_RECOVERED"


def test_ocr_read_is_damaged_and_confidence_is_lower(corpus_dir: Path) -> None:
    clean = Plate(FIXTURE_OCR_CORRUPTED).spaced
    damaged = [
        row
        for row in _load_json(corpus_dir / "anpr" / "plate_reads.json")
        if _hamming(row["plate_text"], clean) == 1
    ]
    assert damaged
    assert all(row["ocr_confidence"] < 0.75 for row in damaged)
    assert all(row["plate_text"] != clean for row in damaged)


def _hamming(left: str, right: str) -> int:
    if len(left) != len(right):
        return 99
    return sum(1 for a, b in zip(left, right, strict=True) if a != b)


def test_insufficient_evidence_read_has_four_substitutions(corpus_dir: Path) -> None:
    clean = Plate(FIXTURE_INSUFFICIENT_EVIDENCE).spaced
    damaged = [
        row
        for row in _load_json(corpus_dir / "anpr" / "plate_reads.json")
        if _hamming(row["plate_text"], clean) == 4
    ]
    assert damaged


def test_five_datasets_are_separate_directories(corpus_dir: Path) -> None:
    for name in SOURCE_IDS:
        assert (corpus_dir / name).is_dir(), name
    assert not (corpus_dir / "staging").exists()
    assert not (corpus_dir / "vehicles.json").exists()
    # No file is shared across sources — each directory is a complete slice.
    names_by_dir = {
        name: {p.name for p in (corpus_dir / name).rglob("*") if p.is_file()}
        for name in SOURCE_IDS
    }
    for left in SOURCE_IDS:
        for right in SOURCE_IDS - {left}:
            shared = names_by_dir[left] & names_by_dir[right]
            assert not shared, f"{left} shares {shared} with {right}"


def test_generator_does_not_import_the_five_stores() -> None:
    root = SRC / "sources" / "generator"
    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for other in SOURCE_IDS:
            assert f"sources.{other}" not in text, f"{path} imports sources.{other}"
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not module.startswith("sources.anpr")
                assert "psycopg" not in module
                assert "pymysql" not in module


def test_cli_module_writes_the_owner_check_path(tmp_path: Path) -> None:
    out = tmp_path / "var" / "corpus"
    result = subprocess.run(
        [sys.executable, "-m", "src.sources.generator", "--out", str(out)],
        cwd=APP_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads((out / "fixtures.json").read_text(encoding="utf-8"))
    assert "scrapped_still_sighted" in data["cohorts"]
    assert data["cohorts"]["scrapped_still_sighted"]
