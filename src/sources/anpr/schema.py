"""§4.1 schema for `anpr`. Column names and types are the assignment — do not tidy them."""

from __future__ import annotations

import sqlite3

# Order matches §4.1. Cameras first: plate_reads references it.
CAMERAS_COLUMNS: tuple[str, ...] = (
    "camera_id",
    "location_name",
    "latitude",
    "longitude",
    "highway_code",
    "jurisdiction",
)
PLATE_READS_COLUMNS: tuple[str, ...] = (
    "read_id",
    "plate_text",
    "ocr_confidence",
    "camera_id",
    "captured_at",
    "lane_no",
    "speed_kmph",
    "image_ref",
)
OBSERVED_VEHICLE_COLUMNS: tuple[str, ...] = (
    "read_id",
    "body_type",
    "colour_seen",
    "axle_count",
    "make_seen",
    "model_seen",
)

# Part C extension relations. Each hangs off a Part A primary key, so a loaded store gains
# them without any existing row changing (`CONTEXT_RELATIONS` in `common.context`).
SPEED_VIOLATION_COLUMNS: tuple[str, ...] = (
    "violation_id",
    "read_id",
    "violation_type",
    "limit_kmph",
    "recorded_kmph",
    "severity",
)
VIOLATION_NOTICE_COLUMNS: tuple[str, ...] = (
    "notice_id",
    "violation_id",
    "issued_on",
    "delivery_status",
    "remarks",
)

DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS cameras (
      camera_id      TEXT PRIMARY KEY,
      location_name  TEXT,
      latitude       REAL,
      longitude      REAL,
      highway_code   TEXT,
      jurisdiction   TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS plate_reads (
      read_id        INTEGER PRIMARY KEY,
      plate_text     TEXT NOT NULL,
      ocr_confidence REAL NOT NULL,
      camera_id      TEXT NOT NULL REFERENCES cameras,
      captured_at    TEXT NOT NULL,
      lane_no        INTEGER,
      speed_kmph     REAL,
      image_ref      TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS observed_vehicle (
      read_id        INTEGER PRIMARY KEY REFERENCES plate_reads,
      body_type      TEXT,
      colour_seen    TEXT,
      axle_count     INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS speed_violation (
      violation_id   TEXT PRIMARY KEY,
      read_id        INTEGER NOT NULL REFERENCES plate_reads,
      violation_type TEXT NOT NULL,
      limit_kmph     REAL,
      recorded_kmph  REAL,
      severity       TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS violation_notice (
      notice_id       TEXT PRIMARY KEY,
      violation_id    TEXT NOT NULL REFERENCES speed_violation,
      issued_on       TEXT,
      delivery_status TEXT,
      remarks         TEXT
    )
    """,
)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Create the §4.1 tables and the Part C extension tables. Idempotent. No rows."""
    conn.execute("PRAGMA foreign_keys=ON")
    for statement in DDL:
        conn.execute(statement)

    from .images import migrate

    migrate(conn)

    # SQLite has no ADD COLUMN IF NOT EXISTS. Never rebuild populated tables.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(observed_vehicle)")}
    for name in ("make_seen", "model_seen"):
        if name not in columns:
            conn.execute(f"ALTER TABLE observed_vehicle ADD COLUMN {name} TEXT")
