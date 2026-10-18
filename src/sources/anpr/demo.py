"""Insert-only ANPR demonstration data; opens only its owning SQLite file."""

from contextlib import closing
from pathlib import Path
from typing import Any

from sources.demo import append_sql
from sources.settings import Settings

from .schema import apply_schema
from .store import connect


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    db = settings.anpr_file(root)
    with closing(connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        apply_schema(conn)
        # Existing image evidence is independent of the original seed image placeholder.
        # Only this field is carried forward; all other native values still preflight.
        native = {name: [dict(r) for r in rows] for name, rows in tables.items()}
        for row in native["plate_reads"]:
            old = conn.execute(
                "SELECT i.image_ref FROM anpr_images i JOIN plate_reads p USING(read_id) "
                "WHERE i.read_id=? AND i.image_ref=p.image_ref", (row["read_id"],)
            ).fetchone()
            if old is not None:
                row["image_ref"] = old[0]
        count = append_sql(conn, native, "?")
    from .images import initialize_images

    initialize_images(db, force=True)
    return count
