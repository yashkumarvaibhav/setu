"""SQLite file for `theft`. A separate file from anpr — never two schemas in one store."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from sources.settings import Settings

Outcome = Literal["created", "already_present"]


def ensure(app_root: Path, settings: Settings) -> Outcome:
    path = settings.theft_file(app_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.is_file() and path.stat().st_size > 0
    _touch(path)
    return "already_present" if existed else "created"


def drop(app_root: Path, settings: Settings) -> None:
    path = settings.theft_file(app_root)
    path.unlink(missing_ok=True)
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def _touch(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("SELECT 1")
        conn.commit()
    finally:
        conn.close()
