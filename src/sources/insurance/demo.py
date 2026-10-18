"""Insert-only insurance data; opens only its owning MariaDB database."""

from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

from sources.demo import append_sql
from sources.settings import Settings

from .store import connect


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    for row in tables["policy"]:
        row["premium_inr"] = Decimal(row["premium_inr"])
    with closing(connect(settings)) as conn:
        try:
            conn.begin()
            count = append_sql(conn, tables, "%s", for_update=True)
            conn.commit()
            return count
        except Exception:
            conn.rollback()
            raise
