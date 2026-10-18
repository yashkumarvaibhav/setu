"""Additive upgrades preserve arbitrary native data and unrelated source/main state."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sources.anpr.schema import DDL as ANPR_DDL
from sources.anpr.schema import apply_schema as upgrade_anpr
from sources.provision import provision
from sources.rto.schema import DDL as RTO_DDL
from sources.rto.schema import apply_schema as upgrade_rto
from sources.rto.store import connect
from sources.settings import load_settings

APP = Path(__file__).resolve().parents[2]


def test_populated_legacy_rto_upgrade_is_nullable_lossless_and_idempotent() -> None:
    provision(APP)
    conn = connect(load_settings(APP))
    try:
        # An isolated transactional schema, rolled back even on assertion failure.
        conn.execute("CREATE SCHEMA part_b_upgrade_test")
        conn.execute("SET LOCAL search_path TO part_b_upgrade_test")
        for statement in RTO_DDL:
            conn.execute(statement.replace("      colour             TEXT,\n", ""))
        conn.execute("INSERT INTO owner(owner_full_name) VALUES ('Synthetic Owner')")
        conn.execute(
            "INSERT INTO registration VALUES "
            "('DL-8C-AB-1234','synthetic-chassis','synthetic-engine',1,"
            "'TESTMAKE','Desk TpyO',NULL,'PETROL','LMV','2026-01-02','DL8C')"
        )
        conn.execute("INSERT INTO fitness VALUES ('DL-8C-AB-1234','2026-12-31',NULL)")
        conn.execute("CREATE TABLE source_audit (entry text)")
        conn.execute("INSERT INTO source_audit VALUES ('preserve audit')")
        before = conn.execute("SELECT *, xmin::text AS version FROM registration").fetchone()
        upgrade_rto(conn)
        row = conn.execute("SELECT *, xmin::text AS version FROM registration").fetchone()
        assert row.pop("colour") is None
        assert row == before
        conn.execute("UPDATE registration SET colour='BULE'")
        after = conn.execute("SELECT *, xmin::text AS version FROM registration").fetchone()
        upgrade_rto(conn)
        assert conn.execute("SELECT *, xmin::text AS version FROM registration").fetchone() == after
        assert (
            conn.execute("SELECT entry FROM source_audit").fetchone()["entry"] == "preserve audit"
        )
        assert (
            conn.execute("SELECT registration_mark FROM fitness").fetchone()["registration_mark"]
            == "DL-8C-AB-1234"
        )
    finally:
        conn.rollback()
        conn.close()


def test_populated_legacy_anpr_upgrade_preserves_raw_read_and_audit() -> None:
    with sqlite3.connect(":memory:") as conn:
        for statement in ANPR_DDL:
            conn.execute(
                statement.replace("      make_seen      TEXT,\n", "").replace(
                    "      model_seen     TEXT,\n", ""
                )
            )
        conn.execute("INSERT INTO cameras(camera_id) VALUES ('synthetic-camera')")
        conn.execute(
            "INSERT INTO plate_reads VALUES "
            "(900060,'DL8CAB1234',0.9,'synthetic-camera','2026-10-18',1,50,NULL)"
        )
        conn.execute("INSERT INTO observed_vehicle VALUES (900060,'SEDAN','BLU',2)")
        conn.execute("CREATE TABLE plate_edit_audit (entry_json TEXT)")
        conn.execute("INSERT INTO plate_edit_audit VALUES ('preserve audit')")
        upgrade_anpr(conn)
        assert conn.execute("SELECT * FROM observed_vehicle").fetchone() == (
            900060,
            "SEDAN",
            "BLU",
            2,
            None,
            None,
        )
        changes = conn.total_changes
        upgrade_anpr(conn)
        assert conn.total_changes == changes
        assert conn.execute("SELECT plate_text FROM plate_reads").fetchone() == ("DL8CAB1234",)
        assert conn.execute("SELECT * FROM plate_edit_audit").fetchone() == ("preserve audit",)
