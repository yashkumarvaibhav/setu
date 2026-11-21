"""A retained store can gain Part C evidence without replacing its core rows."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from common.editing import RecordChange, RecordInsert, UndoChange
from manage.cli import main
from manage.setup import write_configuration
from sources.context_data import ContextDataError, ContextDataReport, install_context_data
from sources.editor import Conflict
from sources.generator import emit_corpus
from sources.generator.build import Corpus
from sources.morth.load import load as load_morth
from sources.morth.schema import CONTEXT_COLLECTIONS, document_id
from sources.morth.store import ensure as ensure_morth
from sources.settings import load_settings
from sources.theft import schema
from sources.theft.store import connect
from wrappers.morth import MorthSource
from wrappers.morth_edit import MorthEditor

APP_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def configured(tmp_path: Path) -> Path:
    write_configuration(tmp_path, "test-operator", "synthetic-test-password")
    (tmp_path / "config").mkdir()
    shutil.copy(APP_ROOT / "config" / "services.toml", tmp_path / "config" / "services.toml")
    return tmp_path


@pytest.fixture()
def retained_theft(configured: Path, corpus: Corpus) -> Path:
    db = load_settings(configured).theft_file(configured)
    with closing(connect(db)) as conn, conn:
        for statement in schema.DDL[:2]:
            conn.execute(statement)
        conn.executemany(
            "INSERT INTO theft_report VALUES (?, ?, ?, ?, ?, ?)",
            [tuple(row[column] for column in schema.THEFT_REPORT_COLUMNS)
             for row in corpus.theft_reports],
        )
        conn.executemany(
            "INSERT INTO scrappage VALUES (?, ?, ?, ?, ?, ?)",
            [tuple(row[column] for column in schema.SCRAPPAGE_COLUMNS) for row in corpus.scrappage],
        )
    return db


def test_native_upgrade_preserves_history_and_skips_missing_or_changed_parents(
    configured: Path, retained_theft: Path, corpus: Corpus, capsys: pytest.CaptureFixture[str],
) -> None:
    missing_fir = corpus.context.recovery_event[0]["fir_no"]
    changed_cert = corpus.context.scrap_inspection[0]["cert_no"]
    with closing(connect(retained_theft)) as conn, conn:
        conn.execute("DELETE FROM theft_report WHERE fir_no=?", (missing_fir,))
        conn.execute("UPDATE scrappage SET facility_name='Edited' WHERE cert_no=?", (changed_cert,))
        conn.execute(
            "INSERT INTO theft_report VALUES (?, ?, ?, ?, ?, ?)",
            ("FIR/LOCAL/NEW", "zz0aaa0900", "2026/07/16", "Local", "Localtown", "NOT_RECOVERED"),
        )
        held = {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
            for table in ("theft_report", "scrappage")
        }

    assert main(["--root", str(configured), "context-data", "theft"]) == 0
    total = sum(corpus.context.counts()["theft"].values())
    message = capsys.readouterr().out
    assert f"inserted {total - 3} Part C rows, 0 already present, 3 skipped" in message
    assert install_context_data(configured, "theft") == ContextDataReport(0, total - 3, 3)
    assert not load_settings(configured).anpr_file(configured).exists()
    with closing(connect(retained_theft, must_exist=True)) as conn:
        for table in ("theft_report", "scrappage"):
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY 1")
            assert [tuple(row) for row in rows] == held[table]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_late_conflict_leaves_no_partial_fixture_inserts(
    configured: Path, retained_theft: Path, corpus: Corpus,
) -> None:
    claimed = {**corpus.context.scrap_inspection[-1], "notes": "Locally edited"}
    with closing(connect(retained_theft)) as conn, conn:
        schema.apply_schema(conn)
        conn.execute(
            "INSERT INTO scrap_inspection VALUES (?, ?, ?, ?, ?, ?)",
            tuple(claimed[column] for column in schema.SCRAP_INSPECTION_COLUMNS),
        )
    with pytest.raises(
        ContextDataError, match=r"scrap_inspection .*fixture key holds different data",
    ):
        install_context_data(configured, "theft")
    with closing(connect(retained_theft)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM theft_investigation").fetchone()[0] == 0
        assert dict(conn.execute("SELECT * FROM scrap_inspection").fetchone()) == claimed


def test_theft_connection_rejects_orphan_rows(configured: Path, retained_theft: Path) -> None:
    install_context_data(configured, "theft")
    with (
        closing(connect(retained_theft, must_exist=True)) as conn,
        conn,
        pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY constraint failed"),
    ):
        conn.execute(
            "INSERT INTO theft_investigation (investigation_id, fir_no) VALUES (?, ?)",
            ("ORPHAN", "MISSING"),
        )


def test_morth_upgrade_preserves_case_documents_and_allocator(
    configured: Path, corpus: Corpus,
) -> None:
    settings = load_settings(configured)
    files = configured / "corpus"
    emit_corpus(files)
    for collection in CONTEXT_COLLECTIONS:
        shutil.rmtree(files / "morth" / collection)
    load_morth(app_root=configured, settings=settings, corpus_dir=files / "morth")
    store = settings.morth_dir(configured)
    selected = corpus.enforcement_cases[0]
    case = store / "enforcement_case" / (document_id("enforcement_case", selected) + ".json")
    case.write_text(json.dumps({**selected, "status": "CLOSED"}), encoding="utf-8")
    preserved = case.read_bytes()
    manifest = store / "manifest.json"
    before_sequence = json.loads(manifest.read_text(encoding="utf-8"))["next_case_seq"]
    audit = store / "source_edit_audit.jsonl"
    audit.write_text("existing audit\n", encoding="utf-8")

    skipped = sum(row["case_ref"] == selected["case_ref"] for row in corpus.context.case_action)
    total = sum(corpus.context.counts()["morth"].values())
    assert skipped > 0
    inserted = total - skipped
    assert install_context_data(configured, "morth") == ContextDataReport(inserted, 0, skipped)
    assert install_context_data(configured, "morth") == ContextDataReport(0, inserted, skipped)
    assert case.read_bytes() == preserved
    assert audit.read_text(encoding="utf-8") == "existing audit\n"
    after = json.loads(manifest.read_text(encoding="utf-8"))
    assert after["next_case_seq"] == before_sequence
    assert after["collections"]["case_action"]["count"] == len(corpus.context.case_action) - skipped


def test_upgrade_requires_an_existing_store(configured: Path) -> None:
    with pytest.raises(ContextDataError, match="requires an existing theft store"):
        install_context_data(configured, "theft")
    assert not load_settings(configured).theft_file(configured).exists()


@pytest.fixture()
def morth_editor(configured: Path) -> MorthEditor:
    settings = load_settings(configured)
    ensure_morth(configured, settings)
    source = MorthSource(configured, settings)
    for table in ("enforcement_case", "challan"):
        (source.database / table).mkdir()
    return MorthEditor(source)


def test_morth_blocks_case_deletion_and_undo_when_actions_reference_it(
    morth_editor: MorthEditor,
) -> None:
    case_key = "MORTH/2026/000801"
    case = RecordInsert(
        relation="enforcement_case", reason="Test case", expected_hash=None, values={
            "case_ref": case_key, "vehicle_id": "ZZ0AAA0001", "opened_on": "01/04/2026",
            "category": "UNINSURED", "severity": "LOW", "status": "OPEN",
            "reported_by_first_name": "Test", "reported_by_last_name": "Officer",
            "evidence_bundle": "{}",
        },
    )
    ref = morth_editor.mutate("enforcement_case", None, case, "insert")["audit_ref"]
    officer = RecordInsert(relation="officer", reason="Test officer", expected_hash=None, values={
        "officer_id": "OFF-001", "officer_name": "Local Officer", "rank": "Inspector",
        "zone": "ZZ-North", "posted_on": "01/04/2025",
    })
    morth_editor.mutate("officer", None, officer, "insert")
    action = RecordInsert(relation="case_action", reason="Test action", expected_hash=None, values={
        "action_id": "ACT-801", "case_ref": case_key, "officer_id": "OFF-001",
        "action": "FILE_NOTE", "taken_on": "02/04/2026", "remarks": "Fixture note",
    })
    morth_editor.mutate("case_action", None, action, "insert")

    baseline = morth_editor.state("enforcement_case", case_key)
    proof = RecordChange(
        expected_hash=baseline["record"]["content_hash"],
        expected_children_hash=baseline["children_hash"],
        reason="Test deletion",
        values={},
    )
    with pytest.raises(Conflict, match="Delete dependent case_action records first"):
        morth_editor.mutate("enforcement_case", case_key, proof, "delete")
    with pytest.raises(Conflict, match="Delete dependent case_action records first"):
        morth_editor.undo(ref, UndoChange(reason="Test undo"))
    assert morth_editor.state("enforcement_case", case_key) == baseline
    assert morth_editor.state("case_action", "ACT-801")["document"]["case_ref"] == case_key


def test_morth_rejects_a_payment_with_no_challan(morth_editor: MorthEditor) -> None:
    payment = RecordInsert(
        relation="challan_payment", reason="Test payment", expected_hash=None, values={
            "receipt_no": "RCP-801", "challan_no": "ABSENT", "attempted_on": "02/04/2026",
            "payment_mode": "CARD", "amount_inr": 2000, "status": "FAILED",
        },
    )
    with pytest.raises(Conflict, match=r"challan_payment\.challan_no refers to a missing challan"):
        morth_editor.mutate("challan_payment", None, payment, "insert")
    assert morth_editor.all_history() == []
