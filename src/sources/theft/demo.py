"""Insert-only theft demonstration data; opens only its owning SQLite file."""

from contextlib import closing
from pathlib import Path
from typing import Any

from sources.demo import append_sql
from sources.settings import Settings

from .store import connect


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    for row in tables["scrappage"]:
        row["hulk_weight_kg"] = float(row["hulk_weight_kg"])
    with closing(connect(settings.theft_file(root))) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        return append_sql(conn, tables, "?")
