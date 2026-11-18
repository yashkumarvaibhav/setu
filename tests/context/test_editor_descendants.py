"""Part C tables can sit two levels below the row being edited — the native editor must cope.

A violation notice references a speed violation which references a plate read. Deleting the
read (an ANPR cascade delete) used to consider only direct children, so the notice would have
blocked it with a foreign-key error; and an Undo must restore every level in parent-first order.
This runs the genuine `sources.editor.Editor` against a real SQLite store loaded from the
generated corpus.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from common.editing import RecordChange, UndoChange
from sources.anpr.load import load
from sources.anpr.store import connect
from sources.editor import Editor
from sources.generator import emit_corpus
from wrappers.anpr import DESCRIPTOR


@pytest.fixture()
def editor(tmp_path: Path) -> Editor:
    emit_corpus(tmp_path / "corpus")
    db = tmp_path / "anpr.sqlite"
    load(db_path=db, corpus_dir=tmp_path / "corpus" / "anpr")
    result = Editor(DESCRIPTOR, lambda: connect(db, must_exist=True), "sqlite")
    result.migrate()
    result.db = db  # type: ignore[attr-defined]
    return result


def _read_with_a_notice(editor: Editor) -> int:
    with sqlite3.connect(editor.db) as conn:  # type: ignore[attr-defined]
        row = conn.execute(
            "SELECT v.read_id FROM speed_violation v "
            "JOIN violation_notice n ON n.violation_id = v.violation_id LIMIT 1"
        ).fetchone()
    assert row is not None, "the corpus has a violation with a notice"
    return int(row[0])


def test_the_dependents_are_listed_nearest_first_through_every_level(editor: Editor) -> None:
    read_id = _read_with_a_notice(editor)
    state = editor.state("plate_reads", read_id)
    relations = [child["relation"] for child in state["children"]]
    assert {"observed_vehicle", "speed_violation", "violation_notice"} <= set(relations)
    assert relations.index("speed_violation") < relations.index("violation_notice")


def test_deleting_a_read_removes_its_notice_and_violation_first(editor: Editor) -> None:
    read_id = _read_with_a_notice(editor)
    state = editor.state("plate_reads", read_id)
    editor.mutate(
        "plate_reads",
        read_id,
        RecordChange(
            expected_hash=state["record"]["content_hash"],
            expected_children_hash=state["children_hash"],
            reason="a cascade delete must reach the grandchild",
        ),
        "delete",
    )
    with sqlite3.connect(editor.db) as conn:  # type: ignore[attr-defined]
        assert conn.execute(
            "SELECT COUNT(*) FROM plate_reads WHERE read_id=?", (read_id,)
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM speed_violation WHERE read_id=?", (read_id,)
        ).fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_undo_restores_every_level_parent_first(editor: Editor) -> None:
    read_id = _read_with_a_notice(editor)
    before = editor.state("plate_reads", read_id)
    result = editor.mutate(
        "plate_reads",
        read_id,
        RecordChange(
            expected_hash=before["record"]["content_hash"],
            expected_children_hash=before["children_hash"],
            reason="delete, then undo",
        ),
        "delete",
    )
    editor.undo(result["audit_ref"], UndoChange(reason="restore the whole subtree"))
    after = editor.state("plate_reads", read_id)
    assert after["record"]["content_hash"] == before["record"]["content_hash"]
    assert after["children_hash"] == before["children_hash"]
    with sqlite3.connect(editor.db) as conn:  # type: ignore[attr-defined]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
