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

# Part C extension relations. Each hangs off a Part A primary key (an FIR, a scrappage
# certificate), so a loaded store gains them without any existing row changing.
THEFT_INVESTIGATION_COLUMNS: tuple[str, ...] = (
    "investigation_id",
    "fir_no",
    "investigating_officer",
    "stage",
    "last_update_on",
    "summary",
)
RECOVERY_EVENT_COLUMNS: tuple[str, ...] = (
    "recovery_id",
    "fir_no",
    "recovered_on",
    "recovery_location",
    "vehicle_condition",
)
SCRAP_INSPECTION_COLUMNS: tuple[str, ...] = (
    "inspection_id",
    "cert_no",
    "inspector_name",
    "inspected_on",
    "outcome",
    "notes",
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
    """
    CREATE TABLE IF NOT EXISTS theft_investigation (
      investigation_id       TEXT PRIMARY KEY,
      fir_no                 TEXT NOT NULL REFERENCES theft_report,
      investigating_officer  TEXT,
      stage                  TEXT,
      last_update_on         TEXT,
      summary                TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recovery_event (
      recovery_id        TEXT PRIMARY KEY,
      fir_no             TEXT NOT NULL REFERENCES theft_report,
      recovered_on       TEXT,
      recovery_location  TEXT,
      vehicle_condition  TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scrap_inspection (
      inspection_id  TEXT PRIMARY KEY,
      cert_no        TEXT NOT NULL REFERENCES scrappage,
      inspector_name TEXT,
      inspected_on   TEXT,
      outcome        TEXT,
      notes          TEXT
    )
    """,
)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Create the §4.4 tables and the Part C extension tables. Idempotent. No rows."""
    for statement in DDL:
        conn.execute(statement)
