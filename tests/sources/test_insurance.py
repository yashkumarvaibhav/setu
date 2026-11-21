"""insurance source schema and loader (`SETU-0007`, `§4.2`, `§6.3`, `H3`, `H6`).

Dates stay VARCHAR DD-MM-YYYY. Status stays a single opaque letter. Plates stay
compact uppercase. A failure should name the column or fixture that broke.
"""

from __future__ import annotations

import ast
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from sources.generator import (
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OVERLAPPING_POLICIES,
    Plate,
    emit_corpus,
)
from sources.insurance.load import LoadError, load
from sources.insurance.store import connect, ensure
from sources.provision import provision
from sources.settings import load_settings

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
INSURANCE_DIR = SRC / "sources" / "insurance"
OTHER_SOURCES = frozenset({"anpr", "rto", "theft", "morth"})
COMPACT = re.compile(r"^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$")
DMY = re.compile(r"^\d{2}-\d{2}-\d{4}$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
POL_STATUS = frozenset({"A", "L", "C", "X"})
COVER = frozenset({"COMPREHENSIVE", "THIRD_PARTY", "OWN_DAMAGE"})


@pytest.fixture(scope="module")
def settings() -> Any:
    provision(APP_ROOT)
    cfg = load_settings(APP_ROOT)
    ensure(cfg)
    return cfg


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    emit_corpus(out)
    return out


@pytest.fixture(scope="module")
def loaded(settings: Any, corpus_dir: Path) -> Any:
    return load(settings=settings, corpus_dir=corpus_dir / "insurance")


def _columns(conn: Any, schema: str, table: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, CHARACTER_MAXIMUM_LENGTH,
                   NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE, COLUMN_KEY
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
            """,
            (schema, table),
        )
        return {row["COLUMN_NAME"]: row for row in cur.fetchall()}


def _tables(conn: Any, schema: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
            """,
            (schema,),
        )
        return {row["TABLE_NAME"] for row in cur.fetchall()}


def _count(conn: Any, sql: str, params: tuple[object, ...] = ()) -> int:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        assert row is not None
        value = next(iter(row.values()))
        return int(value)


def test_schema_matches_section_4_2(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        schema = settings.insurance_database
        assert _tables(conn, schema) - {"source_edit_audit"} == {
            "insurer", "policy", "claim", "surveyor", "claim_assessment",
        }
        insurer = _columns(conn, schema, "insurer")
        policy = _columns(conn, schema, "policy")
        claim = _columns(conn, schema, "claim")
        assert list(insurer) == ["insurer_code", "insurer_name", "irdai_licence"]
        assert insurer["insurer_code"]["DATA_TYPE"] == "varchar"
        assert insurer["insurer_code"]["CHARACTER_MAXIMUM_LENGTH"] == 8
        assert insurer["insurer_code"]["COLUMN_KEY"] == "PRI"
        assert list(policy) == [
            "policy_no",
            "vehicle_regn",
            "insurer_code",
            "cover_type",
            "start_dt",
            "end_dt",
            "premium_inr",
            "pol_status",
        ]
        assert policy["policy_no"]["COLUMN_KEY"] == "PRI"
        assert policy["vehicle_regn"]["DATA_TYPE"] == "text"
        assert policy["vehicle_regn"]["CHARACTER_MAXIMUM_LENGTH"] >= 65535
        assert policy["cover_type"]["DATA_TYPE"] == "enum"
        column_type = str(policy["cover_type"]["COLUMN_TYPE"])
        for label in COVER:
            assert label in column_type
        # H3 — these are VARCHAR holding DD-MM-YYYY, not DATE. A later agent must not 'fix' them.
        for date_col in ("start_dt", "end_dt"):
            assert policy[date_col]["DATA_TYPE"] == "varchar"
            assert policy[date_col]["CHARACTER_MAXIMUM_LENGTH"] == 10
            assert policy[date_col]["IS_NULLABLE"] == "NO"
        assert policy["premium_inr"]["DATA_TYPE"] == "decimal"
        assert int(policy["premium_inr"]["NUMERIC_PRECISION"]) == 10
        assert int(policy["premium_inr"]["NUMERIC_SCALE"]) == 2
        assert policy["pol_status"]["DATA_TYPE"] == "varchar"
        assert policy["pol_status"]["CHARACTER_MAXIMUM_LENGTH"] == 12
        assert list(claim) == [
            "claim_id",
            "policy_no",
            "claim_dt",
            "claim_amount_inr",
            "claim_status",
        ]
        assert claim["claim_dt"]["DATA_TYPE"] == "varchar"
        assert claim["claim_amount_inr"]["DATA_TYPE"] == "decimal"
        assert int(claim["claim_amount_inr"]["NUMERIC_PRECISION"]) == 12
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL
                """,
                (schema,),
            )
            fks = {
                (row["TABLE_NAME"], row["COLUMN_NAME"], row["REFERENCED_TABLE_NAME"],
                 row["REFERENCED_COLUMN_NAME"])
                for row in cur.fetchall()
            }
        assert fks == {
            ("policy", "insurer_code", "insurer", "insurer_code"),
            ("claim", "policy_no", "policy", "policy_no"),
            ("surveyor", "insurer_code", "insurer", "insurer_code"),
            ("claim_assessment", "claim_id", "claim", "claim_id"),
            ("claim_assessment", "surveyor_id", "surveyor", "surveyor_id"),
        }
    finally:
        conn.close()


def test_row_counts_match_the_manifest(
    settings: Any, loaded: Any, corpus_dir: Path
) -> None:
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    expected = manifest["counts"]["insurance"]
    conn = connect(settings)
    try:
        assert _count(conn, "SELECT COUNT(*) AS n FROM insurer") == expected["insurer"]
        assert _count(conn, "SELECT COUNT(*) AS n FROM policy") == expected["policy"]
        assert _count(conn, "SELECT COUNT(*) AS n FROM claim") == expected["claim"]
        assert loaded.insurer == expected["insurer"]
        assert loaded.policy == expected["policy"]
        assert loaded.claim == expected["claim"]
    finally:
        conn.close()


def test_every_plate_is_compact_uppercase(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT vehicle_regn FROM policy")
            plates = [str(row["vehicle_regn"]) for row in cur.fetchall()]
    finally:
        conn.close()
    assert plates
    for plate in plates:
        assert COMPACT.fullmatch(plate), plate
        assert plate == plate.upper()
        assert " " not in plate
        assert "-" not in plate
    overlapping = Plate(FIXTURE_OVERLAPPING_POLICIES).compact
    assert overlapping in plates
    assert Plate(FIXTURE_OVERLAPPING_POLICIES).spaced not in plates
    assert Plate(FIXTURE_OVERLAPPING_POLICIES).hyphenated not in plates
    assert Plate(FIXTURE_OVERLAPPING_POLICIES).lower not in plates
    assert Plate(FIXTURE_NEVER_INSURED).compact not in plates


def test_dates_are_dd_mm_yyyy_text(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT start_dt, end_dt FROM policy")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert rows
    for row in rows:
        start = str(row["start_dt"])
        end = str(row["end_dt"])
        assert DMY.fullmatch(start), start
        assert DMY.fullmatch(end), end
        datetime.strptime(start, "%d-%m-%Y")
        datetime.strptime(end, "%d-%m-%Y")
        assert not ISO_DATE.fullmatch(start)
        assert not ISO_DATE.fullmatch(end)


def test_pol_status_is_a_single_opaque_letter(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT vehicle_regn, pol_status FROM policy")
            rows = cur.fetchall()
        statuses = {str(row["pol_status"]) for row in rows}
        cancelled = [
            str(row["pol_status"])
            for row in rows
            if str(row["vehicle_regn"]) == Plate(FIXTURE_CANCELLED_ONLY).compact
        ]
    finally:
        conn.close()
    assert statuses == POL_STATUS
    assert cancelled
    assert set(cancelled) == {"C"}


def test_overlapping_policies_fixture_has_conflicting_rows(
    settings: Any, loaded: Any, corpus_dir: Path
) -> None:
    assert loaded is not None
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    members = list(manifest["cohorts"]["overlapping_policies"])
    assert FIXTURE_OVERLAPPING_POLICIES in members
    conn = connect(settings)
    try:
        named = _count(
            conn,
            "SELECT COUNT(*) AS n FROM policy WHERE vehicle_regn = %s",
            (Plate(FIXTURE_OVERLAPPING_POLICIES).compact,),
        )
        assert named >= 2
        for canon in members:
            n = _count(
                conn,
                "SELECT COUNT(*) AS n FROM policy WHERE vehicle_regn = %s",
                (Plate(canon).compact,),
            )
            assert n >= 2, canon
    finally:
        conn.close()


def test_loader_is_idempotent(settings: Any, corpus_dir: Path, loaded: Any) -> None:
    second = load(settings=settings, corpus_dir=corpus_dir / "insurance")
    third = load(settings=settings, corpus_dir=corpus_dir / "insurance")
    assert loaded == second == third


def test_missing_corpus_is_an_error(settings: Any, tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="missing"):
        load(settings=settings, corpus_dir=tmp_path / "empty")


def test_insurance_modules_do_not_import_another_source_or_the_generator() -> None:
    for path in sorted(INSURANCE_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                for other in OTHER_SOURCES:
                    assert not name.startswith(f"sources.{other}"), f"{path} imports {name}"
                assert not name.startswith("sources.generator"), f"{path} imports {name}"
                assert "psycopg" not in name
