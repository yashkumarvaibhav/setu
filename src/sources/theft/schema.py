"""§4.4 schema for `theft`. Column names and types are the assignment — do not tidy them."""

from __future__ import annotations

import sqlite3

THEFT_REPORT_COLUMNS: tuple[str, ...] = (
    "fir_no",
    "veh_reg_num",
    "reported_on",
    "police_station",
    "district",
    "recovery_status",
)
SCRAPPAGE_COLUMNS: tuple[str, ...] = (
    "cert_no",
    "veh_reg_num",
    "scrapped_on",
    "facility_code",
    "facility_name",
    "hulk_weight_kg",
)

DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS theft_report (
      fir_no           TEXT PRIMARY KEY,
      veh_reg_num      TEXT NOT NULL,
      reported_on      TEXT NOT NULL,
      police_station   TEXT,
      district         TEXT,
      recovery_status  TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scrappage (
      cert_no          TEXT PRIMARY KEY,
      veh_reg_num      TEXT NOT NULL,
      scrapped_on      TEXT NOT NULL,
      facility_code    TEXT,
      facility_name    TEXT,
      hulk_weight_kg   REAL
    )
    """,
)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Create the two §4.4 tables. Idempotent. Does not load rows."""
    for statement in DDL:
        conn.execute(statement)
