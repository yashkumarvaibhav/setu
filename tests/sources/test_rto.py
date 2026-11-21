"""rto source schema and loader (`SETU-0008`, `§4.3`, `§6.3`, `H3`, `H4`, `H10`).

Plates stay hyphenated. `registered_on` stays a real DATE — this is the one source
where a date is typed, and a later agent must not make it text for symmetry with
`insurance`. `owner_full_name` stays ONE column — `morth` has two, and that
granularity conflict is the input to `§9.7`. A failure should name the column or
fixture that broke.
"""

from __future__ import annotations

import ast
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from sources.generator import (
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    FIXTURE_SIGHTED_NOT_IN_RTO,
    FIXTURE_STOLEN_UNRECOVERED,
    Plate,
    emit_corpus,
)
from sources.provision import provision
from sources.rto.load import LoadError, load
from sources.rto.store import connect, ensure
from sources.settings import load_settings

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
RTO_DIR = SRC / "sources" / "rto"
OTHER_SOURCES = frozenset({"anpr", "insurance", "theft", "morth"})
HYPHENATED = re.compile(r"^ZZ-[0-9][A-Z]-[A-Z]{2}-[0-9]{4}$")
FUEL = frozenset({"PETROL", "DIESEL", "CNG", "EV", "HYBRID"})
VEHICLE_CLASS = frozenset({"LMV", "MCWG", "HGV", "HMV", "LMV-TR"})
MARK_RELATIONS = ("registration", "fitness", "hypothecation")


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
    return load(settings=settings, corpus_dir=corpus_dir / "rto")


def _columns(conn: Any, table: str) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position
            """,
            (table,),
        )
        return {row["column_name"]: row for row in cur.fetchall()}


def _tables(conn: Any) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
            """
        )
        return {row["table_name"] for row in cur.fetchall()}


def _constraints(conn: Any, kind: str) -> set[tuple[str, str]]:
    """(table, column) pairs carrying a PRIMARY KEY / UNIQUE / FOREIGN KEY."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT tc.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = 'public' AND tc.constraint_type = %s
            """,
            (kind,),
        )
        return {(row["table_name"], row["column_name"]) for row in cur.fetchall()}


def _rows(conn: Any, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [dict(row) for row in cur.fetchall()]


def _count(conn: Any, sql: str, params: tuple[object, ...] = ()) -> int:
    return int(_rows(conn, sql, params)[0]["n"])


def test_schema_matches_section_4_3(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        assert _tables(conn) - {"source_edit_audit"} == {
            "owner", "registration", "fitness", "hypothecation", "ownership_transfer",
        }
        owner = _columns(conn, "owner")
        registration = _columns(conn, "registration")
        fitness = _columns(conn, "fitness")
        hypothecation = _columns(conn, "hypothecation")
        assert list(owner) == [
            "owner_id",
            "owner_full_name",
            "father_name",
            "address_line",
            "city",
            "state",
            "pincode",
            "mobile",
        ]
        assert owner["owner_id"]["data_type"] == "integer"
        assert owner["owner_full_name"]["data_type"] == "text"
        assert owner["owner_full_name"]["is_nullable"] == "NO"
        assert list(registration) == [
            "registration_mark",
            "chassis_no",
            "engine_no",
            "owner_id",
            "make",
            "model",
            "variant",
            "fuel",
            "vehicle_class",
            "registered_on",
            "rto_code",
            "colour",
        ]
        assert registration["registration_mark"]["data_type"] == "text"
        assert registration["chassis_no"]["is_nullable"] == "NO"
        assert registration["engine_no"]["is_nullable"] == "NO"
        assert registration["owner_id"]["data_type"] == "integer"
        assert registration["owner_id"]["is_nullable"] == "NO"
        assert list(fitness) == [
            "registration_mark",
            "fitness_valid_upto",
            "puc_valid_upto",
        ]
        assert list(hypothecation) == [
            "registration_mark",
            "financier_name",
            "hp_active",
        ]
        assert hypothecation["hp_active"]["data_type"] == "boolean"
        primary = _constraints(conn, "PRIMARY KEY")
        assert ("owner", "owner_id") in primary
        assert ("registration", "registration_mark") in primary
        assert ("fitness", "registration_mark") in primary
        assert ("hypothecation", "registration_mark") in primary
        assert ("ownership_transfer", "transfer_id") in primary
        assert ("registration", "chassis_no") in _constraints(conn, "UNIQUE")
        foreign = _constraints(conn, "FOREIGN KEY")
        assert ("registration", "owner_id") in foreign
        assert ("fitness", "registration_mark") in foreign
        assert ("hypothecation", "registration_mark") in foreign
        assert {
            ("ownership_transfer", "registration_mark"),
            ("ownership_transfer", "from_owner_id"),
            ("ownership_transfer", "to_owner_id"),
        } <= foreign
    finally:
        conn.close()


def test_registered_on_is_a_real_date_column(settings: Any, loaded: Any) -> None:
    """`H3` — the only source that types its dates. Do not make this text."""
    assert loaded is not None
    conn = connect(settings)
    try:
        registration = _columns(conn, "registration")
        assert registration["registered_on"]["data_type"] == "date"
        assert registration["registered_on"]["is_nullable"] == "NO"
        fitness = _columns(conn, "fitness")
        assert fitness["fitness_valid_upto"]["data_type"] == "date"
        assert fitness["puc_valid_upto"]["data_type"] == "date"
        values = _rows(conn, "SELECT registered_on FROM registration")
        assert values
        for row in values:
            # A DATE column hands back a date object, not a string in some format.
            assert isinstance(row["registered_on"], date)
    finally:
        conn.close()


def test_owner_full_name_is_one_column(settings: Any, loaded: Any) -> None:
    """`H4` — `morth` splits this into first_name + last_name. `§9.7` resolves it."""
    assert loaded is not None
    conn = connect(settings)
    try:
        owner = _columns(conn, "owner")
        assert "owner_full_name" in owner
        assert "first_name" not in owner
        assert "last_name" not in owner
        names = _rows(conn, "SELECT owner_full_name FROM owner LIMIT 5")
        assert names
        for row in names:
            assert " " in str(row["owner_full_name"])
    finally:
        conn.close()


def test_row_counts_match_the_manifest(settings: Any, loaded: Any, corpus_dir: Path) -> None:
    manifest = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    expected = manifest["counts"]["rto"]
    conn = connect(settings)
    try:
        assert _count(conn, "SELECT COUNT(*) AS n FROM owner") == expected["owner"]
        assert _count(conn, "SELECT COUNT(*) AS n FROM registration") == expected["registration"]
        assert _count(conn, "SELECT COUNT(*) AS n FROM fitness") == expected["fitness"]
        assert (
            _count(conn, "SELECT COUNT(*) AS n FROM hypothecation")
            == expected["hypothecation"]
        )
        assert loaded.owner == expected["owner"]
        assert loaded.registration == expected["registration"]
        assert loaded.fitness == expected["fitness"]
        assert loaded.hypothecation == expected["hypothecation"]
    finally:
        conn.close()


def test_every_plate_is_hyphenated_uppercase(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        marks: list[str] = []
        for relation in MARK_RELATIONS:
            rows = _rows(conn, f"SELECT registration_mark FROM {relation}")
            assert rows, relation
            marks.extend(str(row["registration_mark"]) for row in rows)
    finally:
        conn.close()
    for mark in marks:
        assert HYPHENATED.fullmatch(mark), mark
        assert mark == mark.upper()
        assert " " not in mark
    anchor = Plate(FIXTURE_STOLEN_UNRECOVERED)
    assert anchor.hyphenated in marks
    # The other four spellings of the same vehicle must not appear in this source.
    assert anchor.compact not in marks
    assert anchor.spaced not in marks
    assert anchor.lower not in marks


def test_registration_mark_appears_in_all_three_relations(settings: Any, loaded: Any) -> None:
    """`D-004`'s lossy-mediation check reads the anchor from all three."""
    assert loaded is not None
    mark = Plate(FIXTURE_STOLEN_UNRECOVERED).hyphenated
    conn = connect(settings)
    try:
        for relation in MARK_RELATIONS:
            n = _count(
                conn,
                f"SELECT COUNT(*) AS n FROM {relation} WHERE registration_mark = %s",
                (mark,),
            )
            assert n == 1, relation
    finally:
        conn.close()


def test_vocabularies_are_this_source_s_own(settings: Any, loaded: Any) -> None:
    assert loaded is not None
    conn = connect(settings)
    try:
        fuels = {str(row["fuel"]) for row in _rows(conn, "SELECT DISTINCT fuel FROM registration")}
        classes = {
            str(row["vehicle_class"])
            for row in _rows(conn, "SELECT DISTINCT vehicle_class FROM registration")
        }
    finally:
        conn.close()
    assert fuels
    assert fuels <= FUEL
    assert classes
    assert classes <= VEHICLE_CLASS


def test_a_vehicle_absent_from_this_source_stays_absent(settings: Any, loaded: Any) -> None:
    """`H10` — not every vehicle is in every source, and that is signal (`§14`)."""
    assert loaded is not None
    conn = connect(settings)
    try:
        n = _count(
            conn,
            "SELECT COUNT(*) AS n FROM registration WHERE registration_mark = %s",
            (Plate(FIXTURE_SIGHTED_NOT_IN_RTO).hyphenated,),
        )
    finally:
        conn.close()
    assert n == 0


def test_owner_with_two_vehicles_shares_one_owner_row(settings: Any, loaded: Any) -> None:
    """`§12` needs a real owner-level duplicate, not two owners with the same name."""
    assert loaded is not None
    a = Plate(FIXTURE_OWNER_WITH_TWO_VEHICLES).hyphenated
    b = Plate(FIXTURE_OWNER_WITH_TWO_VEHICLES_B).hyphenated
    conn = connect(settings)
    try:
        rows = _rows(
            conn,
            "SELECT registration_mark, owner_id FROM registration "
            "WHERE registration_mark IN (%s, %s)",
            (a, b),
        )
    finally:
        conn.close()
    assert len(rows) == 2
    assert len({row["owner_id"] for row in rows}) == 1


def test_owner_id_sequence_is_past_the_loaded_rows(settings: Any, loaded: Any) -> None:
    """`owner_id` is SERIAL but the corpus supplies ids; the sequence must follow.

    Read through `pg_sequences` rather than `currval`, which is session state and
    is undefined in a connection that has not itself called `nextval`.
    """
    assert loaded is not None
    conn = connect(settings)
    try:
        row = _rows(
            conn,
            "SELECT (SELECT MAX(owner_id) FROM owner) AS highest, "
            "       (SELECT last_value FROM pg_sequences"
            "          WHERE schemaname = 'public'"
            "            AND sequencename = pg_get_serial_sequence("
            "                  'owner', 'owner_id')::regclass::text) AS seq",
        )
    finally:
        conn.close()
    assert int(row[0]["seq"]) >= int(row[0]["highest"])


def test_loader_is_idempotent(settings: Any, corpus_dir: Path, loaded: Any) -> None:
    second = load(settings=settings, corpus_dir=corpus_dir / "rto")
    third = load(settings=settings, corpus_dir=corpus_dir / "rto")
    assert loaded == second == third


def test_missing_corpus_is_an_error(settings: Any, tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="missing"):
        load(settings=settings, corpus_dir=tmp_path / "empty")


def test_rto_modules_do_not_import_another_source_or_the_generator() -> None:
    for path in sorted(RTO_DIR.glob("*.py")):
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
                assert "pymysql" not in name
                assert "sqlite3" not in name
