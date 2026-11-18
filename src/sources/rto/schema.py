"""§4.3 schema for `rto`. Column names and types are the assignment — do not tidy them.

Two shapes here look like inconsistencies and are not. `registered_on` is a real
`DATE`, the only source where a date is typed (`H3`) — `insurance` keeps `VARCHAR`
and `theft` keeps text on purpose. `owner_full_name` is ONE column (`H4`); `morth`
carries `first_name` + `last_name`, and `§9.7` exists to resolve that granularity
conflict. An agent that splits this column or retypes those dates deletes the
heterogeneity the project is built to demonstrate.

`registration_mark` is repeated in `registration`, `fitness` and `hypothecation`
because this is the identity anchor and `D-004`'s lossy-mediation check reads it
from all three.
"""

from __future__ import annotations

from typing import Any

OWNER_COLUMNS: tuple[str, ...] = (
    "owner_id",
    "owner_full_name",
    "father_name",
    "address_line",
    "city",
    "state",
    "pincode",
    "mobile",
)
REGISTRATION_COLUMNS: tuple[str, ...] = (
    "registration_mark",
    "chassis_no",
    "engine_no",
    "owner_id",
    "make",
    "model",
    "variant",
    "fuel",
    "vehicle_class",
    "registered_on",
    "rto_code",
    "colour",
)
FITNESS_COLUMNS: tuple[str, ...] = (
    "registration_mark",
    "fitness_valid_upto",
    "puc_valid_upto",
)
HYPOTHECATION_COLUMNS: tuple[str, ...] = (
    "registration_mark",
    "financier_name",
    "hp_active",
)

# Part C extension relation: a registration changing hands. Both owner columns reference
# `owner`, so the previous owner and the current one are one join away from a vehicle.
OWNERSHIP_TRANSFER_COLUMNS: tuple[str, ...] = (
    "transfer_id",
    "registration_mark",
    "from_owner_id",
    "to_owner_id",
    "transferred_on",
    "reason",
)

# Columns this source stores as a real DATE. The loader parses them from the
# corpus rather than letting PostgreSQL coerce a string, so a malformed corpus
# date fails at load with the row that caused it.
DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "registration": ("registered_on",),
    "fitness": ("fitness_valid_upto", "puc_valid_upto"),
    "hypothecation": (),
    "owner": (),
    "ownership_transfer": ("transferred_on",),
}

DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS owner (
      owner_id         SERIAL PRIMARY KEY,
      owner_full_name  TEXT NOT NULL,
      father_name      TEXT,
      address_line     TEXT,
      city             TEXT,
      state            TEXT,
      pincode          TEXT,
      mobile           TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS registration (
      registration_mark  TEXT PRIMARY KEY,
      chassis_no         TEXT UNIQUE NOT NULL,
      engine_no          TEXT NOT NULL,
      owner_id           INTEGER NOT NULL REFERENCES owner,
      make               TEXT,
      model              TEXT,
      variant            TEXT,
      fuel               TEXT,
      vehicle_class      TEXT,
      registered_on      DATE NOT NULL,
      rto_code           TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fitness (
      registration_mark   TEXT PRIMARY KEY REFERENCES registration,
      fitness_valid_upto  DATE,
      puc_valid_upto      DATE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS hypothecation (
      registration_mark  TEXT PRIMARY KEY REFERENCES registration,
      financier_name     TEXT,
      hp_active          BOOLEAN
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ownership_transfer (
      transfer_id        TEXT PRIMARY KEY,
      registration_mark  TEXT NOT NULL REFERENCES registration ON UPDATE CASCADE,
      from_owner_id      INTEGER NOT NULL REFERENCES owner,
      to_owner_id        INTEGER NOT NULL REFERENCES owner,
      transferred_on     DATE NOT NULL,
      reason             TEXT
    )
    """,
)


def apply_schema(conn: Any) -> None:
    """Create the §4.3 tables and the Part C extension table. Idempotent. No rows."""
    with conn.cursor() as cur:
        for statement in DDL:
            cur.execute(statement)
        # B§3: additive only; existing values remain unknown until explicitly edited.
        cur.execute("ALTER TABLE registration ADD COLUMN IF NOT EXISTS colour TEXT")

        # Explicit plate renames update the parent and both child keys before commit.
        # Keep checks immediate in every other transaction; no cross-source cascade.
        for table in ('fitness', 'hypothecation'):
            cur.execute(f'ALTER TABLE {table} ALTER CONSTRAINT '
                        f'{table}_registration_mark_fkey DEFERRABLE INITIALLY IMMEDIATE')
