"""SQLite file for `theft`. A separate file from anpr — never two schemas in one store."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from sources.settings import Settings

from .schema import apply_schema

Outcome = Literal["created", "already_present"]


def connect(path: Path, *, must_exist: bool = False) -> sqlite3.Connection:
    """Open this source's file with WAL and foreign key checks. Never opens anpr.

    ``must_exist`` is for the editor: a missing store stays unavailable, never recreated.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = (
        sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
        if must_exist
        else sqlite3.connect(path)
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def ensure(app_root: Path, settings: Settings) -> Outcome:
    path = settings.theft_file(app_root)
    existed = path.is_file() and path.stat().st_size > 0
    conn = connect(path)
    try:
        apply_schema(conn)
        conn.commit()
    finally:
        conn.close()
    return "already_present" if existed else "created"


def drop(app_root: Path, settings: Settings) -> None:
    path = settings.theft_file(app_root)
    path.unlink(missing_ok=True)
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)
