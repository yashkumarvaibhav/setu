"""Insert-only ANPR demonstration data; opens only its owning SQLite file."""

from contextlib import closing
from pathlib import Path
from typing import Any

from sources.demo import append_sql
from sources.settings import Settings

from .schema import apply_schema
from .store import connect


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    with closing(connect(settings.anpr_file(root))) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        apply_schema(conn)
        return append_sql(conn, tables, "?")
