"""Only existing plate_text edits. SQLite data and before/after audit share one commit."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.records import NativeRecord, PlateEdit, content_hash
from sources.anpr.schema import PLATE_READS_COLUMNS
from sources.anpr.store import connect

AUDIT_DDL = """CREATE TABLE IF NOT EXISTS plate_edit_audit (
    audit_ref INTEGER PRIMARY KEY,
    read_id INTEGER NOT NULL,
    entry_json TEXT NOT NULL
)"""


class EditConflict(ValueError):
    """Expected before-image differs from current committed row."""


def migrate(path: Path) -> None:
    with closing(connect(path)) as conn, conn:
        conn.execute(AUDIT_DDL)


def _row(conn: sqlite3.Connection, read_id: int) -> NativeRecord:
    result = conn.execute(
        f"SELECT {', '.join(PLATE_READS_COLUMNS)} FROM plate_reads WHERE read_id=?", (read_id,)
    ).fetchone()
    if result is None:
        raise KeyError("ANPR read not found")
    values = dict(result)
    return NativeRecord(
        source_id="anpr",
        relation="plate_reads",
        key={"read_id": read_id},
        values=values,
        content_hash=content_hash(values),
    )


def read(path: Path, read_id: int) -> NativeRecord:
    with closing(connect(path)) as conn:
        return _row(conn, read_id)


def history(path: Path, read_id: int) -> list[dict[str, Any]]:
    with closing(connect(path)) as conn:
        return [
            dict(json.loads(row[0]), audit_ref=row[1])
            for row in conn.execute(
                "SELECT entry_json, audit_ref FROM plate_edit_audit WHERE read_id=? "
                "ORDER BY audit_ref DESC",
                (read_id,),
            ).fetchall()
        ]


def patch(path: Path, read_id: int, body: PlateEdit) -> dict[str, Any]:
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _row(conn, read_id)
        if before.content_hash != body.expected_hash:
            raise EditConflict("Record changed; reload before saving")
        conn.execute(
            "UPDATE plate_reads SET plate_text=? WHERE read_id=?", (body.plate_text, read_id)
        )
        after = _row(conn, read_id)
        locator = {"source_id": "anpr", "relation": "plate_reads", "key": {"read_id": read_id}}
        entry = {
            "old_locator": locator,
            "new_locator": locator,
            "before": before.values,
            "after": after.values,
            "actor": body.actor,
            "reason": body.reason,
            "evidence": body.evidence,
            "config_version": body.config_version,
            "rule_version": None,
            "dictionary_version": None,
            "at": datetime.now(UTC).isoformat(),
        }
        cursor = conn.execute(
            "INSERT INTO plate_edit_audit(read_id,entry_json) VALUES (?,?)",
            (read_id, json.dumps(entry, sort_keys=True)),
        )
        return {"record": after.model_dump(mode="json"), "audit_ref": cursor.lastrowid}
