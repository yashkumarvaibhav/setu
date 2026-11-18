"""theft source schema and loader (`SETU-0009`, `§4.4`, `§6.3`, `H3`, `H13`).

Plates stay lowercase and compact. Dates stay YYYY/MM/DD text. recovery_status
keeps its own words — the matcher must later refuse to pair them with other
status columns.
"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from sources.generator import (
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    Plate,
    emit_corpus,
)
from sources.theft.load import LoadError, load
from sources.theft.schema import apply_schema
from sources.theft.store import connect

APP_ROOT = Path(__file__).resolve().parents[2]
THEFT_DIR = APP_ROOT / "src" / "sources" / "theft"
OTHER_SOURCES = frozenset({"anpr", "insurance", "rto", "morth"})
LOWER_COMPACT = re.compile(r"^zz[0-9][a-z][a-z]{2}[0-9]{4}$")
SLASH_DATE = re.compile(r"^\d{4}/\d{2}/\d{2}$")
DMY = re.compile(r"^\d{2}-\d{2}-\d{4}$")
RECOVERY = frozenset({"NOT_RECOVERED", "RECOVERED", "PARTIAL"})

THEFT_REPORT_SHAPE = [
    ("fir_no", "TEXT", 0, 1),
    ("veh_reg_num", "TEXT", 1, 0),
    ("reported_on", "TEXT", 1, 0),
    ("police_station", "TEXT", 0, 0),
    ("district", "TEXT", 0, 0),
    ("recovery_status", "TEXT", 0, 0),
]
SCRAPPAGE_SHAPE = [
    ("cert_no", "TEXT", 0, 1),
    ("veh_reg_num", "TEXT", 1, 0),
    ("scrapped_on", "TEXT", 1, 0),
    ("facility_code", "TEXT", 0, 0),
    ("facility_name", "TEXT", 0, 0),
    ("hulk_weight_kg", "REAL", 0, 0),
]


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    emit_corpus(out)
    return out


@pytest.fixture
def theft_db(tmp_path: Path, corpus_dir: Path) -> Path:
    path = tmp_path / "theft.sqlite"
    load(db_path=path, corpus_dir=corpus_dir / "theft")
    return path


def _shape(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, int, int]]:
    return [
        (str(row["name"]), str(row["type"]), int(row["notnull"]), int(row["pk"]))
        for row in conn.execute(f"PRAGMA table_info({table})")
    ]


def _user_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row["name"])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _dump(conn: sqlite3.Connection) -> dict[str, tuple[tuple[object, ...], ...]]:
    out: dict[str, tuple[tuple[object, ...], ...]] = {}
    for table in ("theft_report", "scrappage"):
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
        out[table] = tuple(tuple(row) for row in rows)
    return out


def test_schema_matches_section_4_4(tmp_path: Path) -> None:
    conn = connect(tmp_path / "theft.sqlite")
    try:
        apply_schema(conn)
        conn.commit()
        assert _user_tables(conn) == {
            "theft_report", "scrappage",
            "theft_investigation", "recovery_event", "scrap_inspection",
        }
        assert _shape(conn, "theft_report") == THEFT_REPORT_SHAPE
        assert _shape(conn, "scrappage") == SCRAPPAGE_SHAPE
        # §4.4 does not declare a relationship between the two tables.
        theft_fk = conn.execute("PRAGMA foreign_key_list(theft_report)").fetchall()
        scrap_fk = conn.execute("PRAGMA foreign_key_list(scrappage)").fetchall()
        assert theft_fk == []
        assert scrap_fk == []
        # Part C extension tables hang off the two Part A keys; the Part A tables still do not
        # reference each other.
        for child, parent, column in (
            ("theft_investigation", "theft_report", "fir_no"),
            ("recovery_event", "theft_report", "fir_no"),
            ("scrap_inspection", "scrappage", "cert_no"),
        ):
            fks = conn.execute(f"PRAGMA foreign_key_list({child})").fetchall()
            assert {(row["table"], row["from"]) for row in fks} == {(parent, column)}
    finally:
        conn.close()


def test_row_counts_match_the_manifest(theft_db: Path, corpus_dir: Path) -> None:
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    expected = manifest["counts"]["theft"]
    conn = connect(theft_db)
    try:
        reports = conn.execute("SELECT COUNT(*) FROM theft_report").fetchone()
        scraps = conn.execute("SELECT COUNT(*) FROM scrappage").fetchone()
        assert reports is not None and scraps is not None
        assert int(reports[0]) == expected["theft_report"]
        assert int(scraps[0]) == expected["scrappage"]
    finally:
        conn.close()


def test_every_plate_is_lowercase_compact(theft_db: Path) -> None:
    conn = connect(theft_db)
    try:
        plates = [
            str(row["veh_reg_num"])
            for row in conn.execute(
                "SELECT veh_reg_num FROM theft_report UNION ALL SELECT veh_reg_num FROM scrappage"
            )
        ]
    finally:
        conn.close()
    assert plates
    for plate in plates:
        assert LOWER_COMPACT.fullmatch(plate), plate
        assert plate == plate.lower()
        assert " " not in plate
        assert "-" not in plate
    recovered = Plate(FIXTURE_STOLEN_RECOVERED).lower
    unrecovered = Plate(FIXTURE_STOLEN_UNRECOVERED).lower
    scrapped = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).lower
    assert recovered in plates
    assert unrecovered in plates
    assert scrapped in plates
    assert Plate(FIXTURE_STOLEN_RECOVERED).compact not in plates
    assert Plate(FIXTURE_STOLEN_RECOVERED).spaced not in plates
    assert Plate(FIXTURE_STOLEN_RECOVERED).hyphenated not in plates


def test_dates_are_yyyy_mm_dd_slash_text(theft_db: Path) -> None:
    conn = connect(theft_db)
    try:
        stamps = [
            str(row[0])
            for row in conn.execute(
                "SELECT reported_on FROM theft_report UNION ALL SELECT scrapped_on FROM scrappage"
            )
        ]
    finally:
        conn.close()
    assert stamps
    for stamp in stamps:
        assert SLASH_DATE.fullmatch(stamp), stamp
        datetime.strptime(stamp, "%Y/%m/%d")
        assert not DMY.fullmatch(stamp)
        assert "T" not in stamp


def test_recovery_status_includes_recovered_and_unrecovered(theft_db: Path) -> None:
    conn = connect(theft_db)
    try:
        rows = conn.execute(
            "SELECT veh_reg_num, recovery_status FROM theft_report"
        ).fetchall()
    finally:
        conn.close()
    statuses = {str(row["recovery_status"]) for row in rows}
    assert statuses <= RECOVERY
    assert "RECOVERED" in statuses
    assert "NOT_RECOVERED" in statuses
    by_plate = {str(row["veh_reg_num"]): str(row["recovery_status"]) for row in rows}
    assert by_plate[Plate(FIXTURE_STOLEN_RECOVERED).lower] == "RECOVERED"
    assert by_plate[Plate(FIXTURE_STOLEN_UNRECOVERED).lower] == "NOT_RECOVERED"


def test_scrapped_still_sighted_fixture_is_in_scrappage(
    theft_db: Path, corpus_dir: Path
) -> None:
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    members = list(manifest["cohorts"]["scrapped_still_sighted"])
    assert FIXTURE_SCRAPPED_STILL_SIGHTED in members
    conn = connect(theft_db)
    try:
        stored = {
            str(row["veh_reg_num"])
            for row in conn.execute("SELECT veh_reg_num FROM scrappage")
        }
    finally:
        conn.close()
    for canon in members:
        assert Plate(canon).lower in stored, canon


def test_loader_is_idempotent(tmp_path: Path, corpus_dir: Path) -> None:
    path = tmp_path / "theft.sqlite"
    first = load(db_path=path, corpus_dir=corpus_dir / "theft")
    conn = connect(path)
    try:
        snapshot = _dump(conn)
    finally:
        conn.close()
    second = load(db_path=path, corpus_dir=corpus_dir / "theft")
    assert first == second
    conn = connect(path)
    try:
        assert _dump(conn) == snapshot
    finally:
        conn.close()


def test_loader_does_not_touch_anpr_sqlite(tmp_path: Path, corpus_dir: Path) -> None:
    anpr = tmp_path / "anpr.sqlite"
    anpr.write_bytes(b"not-theft")
    load(db_path=tmp_path / "theft.sqlite", corpus_dir=corpus_dir / "theft")
    assert anpr.read_bytes() == b"not-theft"


def test_missing_corpus_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="missing"):
        load(db_path=tmp_path / "theft.sqlite", corpus_dir=tmp_path / "empty")


def test_theft_modules_do_not_import_another_source_or_the_generator() -> None:
    for path in sorted(THEFT_DIR.glob("*.py")):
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
