"""anpr source schema and loader (`SETU-0006`, `§4.1`, `§6.3`).

Pins this source's own format and named fixtures. A failure should say which
table, plate spelling or cohort broke — not that a count drifted.
"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from sources.anpr.load import LoadError, load
from sources.anpr.schema import apply_schema
from sources.anpr.store import connect
from sources.generator import (
    FIXTURE_INSURED_NO_ANPR,
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    Plate,
    emit_corpus,
)
from sources.generator.plates import OCR_CONFUSIONS

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
ANPR_DIR = SRC / "sources" / "anpr"
OTHER_SOURCES = frozenset({"insurance", "rto", "theft", "morth"})
SPACED_FORMAT = re.compile(r"^ZZ [0-9A-Z]{2} [0-9A-Z]{2} [0-9A-Z]{4}$")
STRICT_RESERVED_SPACED = re.compile(r"^ZZ [0-9][A-Z] [A-Z]{2} [0-9]{4}$")
ISO_UTC = "%Y-%m-%dT%H:%M:%SZ"

# §4.1 — (name, declared type, notnull, pk). INTEGER PRIMARY KEY reports notnull=0.
CAMERAS_SHAPE = [
    ("camera_id", "TEXT", 0, 1),
    ("location_name", "TEXT", 0, 0),
    ("latitude", "REAL", 0, 0),
    ("longitude", "REAL", 0, 0),
    ("highway_code", "TEXT", 0, 0),
    ("jurisdiction", "TEXT", 0, 0),
]
PLATE_READS_SHAPE = [
    ("read_id", "INTEGER", 0, 1),
    ("plate_text", "TEXT", 1, 0),
    ("ocr_confidence", "REAL", 1, 0),
    ("camera_id", "TEXT", 1, 0),
    ("captured_at", "TEXT", 1, 0),
    ("lane_no", "INTEGER", 0, 0),
    ("speed_kmph", "REAL", 0, 0),
    ("image_ref", "TEXT", 0, 0),
]
OBSERVED_SHAPE = [
    ("read_id", "INTEGER", 0, 1),
    ("body_type", "TEXT", 0, 0),
    ("colour_seen", "TEXT", 0, 0),
    ("axle_count", "INTEGER", 0, 0),
    ("make_seen", "TEXT", 0, 0),
    ("model_seen", "TEXT", 0, 0),
]


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    emit_corpus(out)
    return out


@pytest.fixture
def anpr_db(tmp_path: Path, corpus_dir: Path) -> Path:
    path = tmp_path / "anpr.sqlite"
    load(db_path=path, corpus_dir=corpus_dir / "anpr")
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
    for table in ("cameras", "plate_reads", "observed_vehicle"):
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
        out[table] = tuple(tuple(row) for row in rows)
    return out


def _is_ocr_variant(damaged: str, clean: str) -> bool:
    if len(damaged) != len(clean):
        return False
    diffs = [(left, right) for left, right in zip(clean, damaged, strict=True) if left != right]
    return bool(diffs) and all(OCR_CONFUSIONS.get(left) == right for left, right in diffs)


def test_schema_matches_section_4_1(tmp_path: Path) -> None:
    conn = connect(tmp_path / "anpr.sqlite")
    try:
        apply_schema(conn)
        conn.commit()
        assert _user_tables(conn) == {
            "cameras", "plate_reads", "observed_vehicle", "anpr_images", "anpr_image_versions",
            "speed_violation", "violation_notice",
        }
        assert _shape(conn, "cameras") == CAMERAS_SHAPE
        assert _shape(conn, "plate_reads") == PLATE_READS_SHAPE
        assert _shape(conn, "observed_vehicle") == OBSERVED_SHAPE
        # §4 writes `REFERENCES cameras` / `REFERENCES plate_reads` without a
        # column list; SQLite then reports `to` as NULL.
        plate_fk = conn.execute("PRAGMA foreign_key_list(plate_reads)").fetchall()
        assert {(row["table"], row["from"]) for row in plate_fk} == {("cameras", "camera_id")}
        observed_fk = conn.execute("PRAGMA foreign_key_list(observed_vehicle)").fetchall()
        assert {(row["table"], row["from"]) for row in observed_fk} == {
            ("plate_reads", "read_id")
        }
        # Part C extension tables hang off Part A keys (and each other).
        violation_fk = conn.execute("PRAGMA foreign_key_list(speed_violation)").fetchall()
        assert {(row["table"], row["from"]) for row in violation_fk} == {
            ("plate_reads", "read_id")
        }
        notice_fk = conn.execute("PRAGMA foreign_key_list(violation_notice)").fetchall()
        assert {(row["table"], row["from"]) for row in notice_fk} == {
            ("speed_violation", "violation_id")
        }
    finally:
        conn.close()


def test_plate_reads_require_a_known_camera(tmp_path: Path) -> None:
    conn = connect(tmp_path / "anpr.sqlite")
    try:
        apply_schema(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO plate_reads "
                "(read_id, plate_text, ocr_confidence, camera_id, captured_at) "
                "VALUES (1, 'ZZ 0A AA 0001', 0.9, 'CAM-MISSING', '2026-09-01T00:00:00Z')"
            )
    finally:
        conn.close()


def test_row_counts_match_the_manifest(anpr_db: Path, corpus_dir: Path) -> None:
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    expected = manifest["counts"]["anpr"]
    conn = connect(anpr_db)
    try:
        cameras = conn.execute("SELECT COUNT(*) FROM cameras").fetchone()
        reads = conn.execute("SELECT COUNT(*) FROM plate_reads").fetchone()
        observed = conn.execute("SELECT COUNT(*) FROM observed_vehicle").fetchone()
        assert cameras is not None and reads is not None and observed is not None
        assert int(cameras[0]) == expected["cameras"]
        assert int(reads[0]) == expected["plate_reads"]
        assert int(observed[0]) == expected["observed_vehicle"]
    finally:
        conn.close()


def test_every_plate_is_spaced_uppercase_and_nothing_else(anpr_db: Path) -> None:
    conn = connect(anpr_db)
    try:
        plates = [
            str(row["plate_text"]) for row in conn.execute("SELECT plate_text FROM plate_reads")
        ]
    finally:
        conn.close()
    assert plates
    for plate in plates:
        assert SPACED_FORMAT.fullmatch(plate), plate
        assert plate == plate.upper()
        assert " " in plate
        assert "-" not in plate
    scrapped = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).spaced
    assert scrapped in plates
    assert Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).compact not in plates
    assert Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).hyphenated not in plates
    assert Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).lower not in plates
    assert Plate(FIXTURE_INSURED_NO_ANPR).spaced not in plates


def test_captured_at_is_iso8601_utc(anpr_db: Path) -> None:
    conn = connect(anpr_db)
    try:
        stamps = [
            str(row["captured_at"]) for row in conn.execute("SELECT captured_at FROM plate_reads")
        ]
    finally:
        conn.close()
    assert stamps
    for stamp in stamps:
        datetime.strptime(stamp, ISO_UTC)
        assert stamp.endswith("Z")


def test_ocr_corrupted_fixture_is_stored_damaged_with_lower_confidence(anpr_db: Path) -> None:
    clean = Plate(FIXTURE_OCR_CORRUPTED).spaced
    conn = connect(anpr_db)
    try:
        rows = conn.execute("SELECT plate_text, ocr_confidence FROM plate_reads").fetchall()
    finally:
        conn.close()
    clean_rows = [row for row in rows if str(row["plate_text"]) == clean]
    variants = [
        row for row in rows if _is_ocr_variant(str(row["plate_text"]), clean)
    ]
    assert clean_rows, f"missing clean reads for {FIXTURE_OCR_CORRUPTED}"
    assert variants, f"loader repaired {FIXTURE_OCR_CORRUPTED}; OCR damage must be stored"
    assert all(float(row["ocr_confidence"]) >= 0.90 for row in clean_rows)
    assert all(float(row["ocr_confidence"]) < 0.70 for row in variants)
    damaged = [row for row in rows if not STRICT_RESERVED_SPACED.fullmatch(str(row["plate_text"]))]
    assert damaged
    assert all(float(row["ocr_confidence"]) < 0.70 for row in damaged)


def test_loader_is_idempotent(tmp_path: Path, corpus_dir: Path) -> None:
    path = tmp_path / "anpr.sqlite"
    first = load(db_path=path, corpus_dir=corpus_dir / "anpr")
    conn = connect(path)
    try:
        snapshot = _dump(conn)
    finally:
        conn.close()
    second = load(db_path=path, corpus_dir=corpus_dir / "anpr")
    assert first == second
    conn = connect(path)
    try:
        assert _dump(conn) == snapshot
    finally:
        conn.close()


def test_loader_does_not_touch_a_sibling_sqlite_file(tmp_path: Path, corpus_dir: Path) -> None:
    theft = tmp_path / "theft.sqlite"
    theft.write_bytes(b"not-anpr")
    load(db_path=tmp_path / "anpr.sqlite", corpus_dir=corpus_dir / "anpr")
    assert theft.read_bytes() == b"not-anpr"


def test_missing_corpus_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="missing"):
        load(db_path=tmp_path / "anpr.sqlite", corpus_dir=tmp_path / "empty")


def test_anpr_modules_do_not_import_another_source_or_the_generator() -> None:
    for path in sorted(ANPR_DIR.glob("*.py")):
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
                if name.startswith("sources.generator"):
                    # B§2/B§9: source-local creation/startup may use independent seed truth.
                    # The image read/info paths do not import generator/labels.
                    assert path.name == "images.py"
                    assert name == "sources.generator.plate_images"
