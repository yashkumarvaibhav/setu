"""Insert-only RTO demonstration data; opens only its owning PostgreSQL database."""

from datetime import date
from pathlib import Path
from typing import Any

from sources.demo import append_sql
from sources.settings import Settings

from .schema import DATE_COLUMNS, apply_schema
from .store import connect


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    for table, rows in tables.items():
        for row in rows:
            for column in DATE_COLUMNS[table]:
                if row.get(column) is not None:
                    row[column] = date.fromisoformat(row[column])
    with connect(settings) as conn:
        apply_schema(conn)
        conn.execute(
            "LOCK TABLE owner, registration, fitness, hypothecation IN SHARE ROW EXCLUSIVE MODE"
        )
        return append_sql(conn, tables, "%s", for_update=True)
