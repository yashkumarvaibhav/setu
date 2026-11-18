"""A store that already holds Part A/B data gains the Part C tables in place.

Retained Docker volumes and native stores are never reseeded (`README` upgrade rules), so the
extension relations must appear without touching a single existing row: SQLite and PostgreSQL/
MariaDB wrappers apply the additive `CREATE TABLE IF NOT EXISTS` at startup, and a document
store simply treats a missing collection as empty. A loader given an older corpus slice loads
the extension relations empty rather than failing.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from common.vocabulary import WireFormat
from sources.generator import emit_corpus
from sources.morth.load import load as load_morth
from sources.settings import Settings
from sources.theft import schema as theft_schema
from sources.theft.load import load as load_theft
from wrappers.framework import create_app
from wrappers.morth import MorthSource
from wrappers.theft import TheftSource


def _settings() -> Settings:
    secret = "s" * 20
    return Settings(
        pg_admin_user="a", pg_admin_password=secret + "1", pg_admin_database="a",
        pg_host="127.0.0.1", pg_port=1, rto_user="r", rto_password=secret + "2",
        rto_database="r", mariadb_root_password=secret + "3", mariadb_host="127.0.0.1",
        mariadb_port=2, insurance_user="i", insurance_password=secret + "4",
        insurance_database="i", anpr_relpath="anpr.sqlite", theft_relpath="theft.sqlite",
        morth_relpath="morth",
    )


def _part_a_only_theft(db: Path) -> None:
    """A store exactly as a Part A/B install left it: two tables and their rows."""
    conn = sqlite3.connect(db)
    with conn:
        for statement in theft_schema.DDL[:2]:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO theft_report VALUES "
            "('FIR/OLD/1','zz0aaa0001','2026/07/16','Old PS','Oldtown','NOT_RECOVERED')"
        )
    conn.close()


def test_a_retained_theft_store_gains_the_extension_tables_without_losing_a_row(
    tmp_path: Path,
) -> None:
    db = tmp_path / "theft.sqlite"
    _part_a_only_theft(db)
    TheftSource(tmp_path, _settings())
    with sqlite3.connect(db) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"theft_investigation", "recovery_event", "scrap_inspection"} <= tables
        assert conn.execute("SELECT fir_no FROM theft_report").fetchall() == [("FIR/OLD/1",)]


def test_the_migrated_store_answers_context_with_empty_children(tmp_path: Path) -> None:
    db = tmp_path / "theft.sqlite"
    _part_a_only_theft(db)
    source = TheftSource(tmp_path, _settings())
    client = TestClient(create_app(source, WireFormat.CSV))
    body = client.get("/context", params={"key": "zz0aaa0001"}).json()
    assert body["seed_count"] == 1
    assert body["visited_relations"] == ["theft_report"], "no child rows yet — and no error"


def test_a_missing_store_is_not_created_by_a_wrapper_start(tmp_path: Path) -> None:
    TheftSource(tmp_path, _settings())
    assert not (tmp_path / "theft.sqlite").exists()


def test_an_older_corpus_slice_loads_the_extension_relations_empty(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    emit_corpus(corpus)
    theft_dir = corpus / "theft"
    for name in ("theft_investigation", "recovery_event", "scrap_inspection"):
        (theft_dir / f"{name}.csv").unlink()
    report = load_theft(db_path=tmp_path / "theft.sqlite", corpus_dir=theft_dir)
    assert report.theft_report == 20 and report.scrappage == 25
    assert (report.theft_investigation, report.recovery_event, report.scrap_inspection) == (0, 0, 0)


def test_a_retained_document_store_treats_a_missing_collection_as_empty(tmp_path: Path) -> None:
    """A MoRTH store written before Part C has no `officer/` directory — and still answers."""
    corpus = tmp_path / "corpus"
    emit_corpus(corpus)
    settings = _settings()
    (tmp_path / "morth").mkdir()
    load_morth(app_root=tmp_path, settings=settings, corpus_dir=corpus / "morth")
    for collection in ("officer", "case_action", "challan_payment"):
        for path in (tmp_path / "morth" / collection).glob("*.json"):
            path.unlink()
        (tmp_path / "morth" / collection).rmdir()
    source = MorthSource(tmp_path, settings)
    client = TestClient(create_app(source, WireFormat.JSON))
    health = client.get("/health").json()
    assert health["status"] == "HEALTHY"
    assert {c["relation"]: c["row_count"] for c in health["row_counts"]}["officer"] == 0
    answer = json.loads(client.get("/query", params={"relation": "officer"}).text)["payload"]
    assert answer["rows"] == [] and answer["matched_row_count"] == 0
    context = client.get("/context", params={"key": "ZZ0AAA0005"}).json()
    assert context["seed_count"] == 2 and "enforcement_case" in context["visited_relations"]
