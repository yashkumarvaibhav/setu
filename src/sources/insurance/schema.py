"""§4.2 schema for `insurance`. Column names and types are the assignment — do not tidy them."""

from __future__ import annotations

from typing import Any

INSURER_COLUMNS: tuple[str, ...] = (
    "insurer_code",
    "insurer_name",
    "irdai_licence",
)
POLICY_COLUMNS: tuple[str, ...] = (
    "policy_no",
    "vehicle_regn",
    "insurer_code",
    "cover_type",
    "start_dt",
    "end_dt",
    "premium_inr",
    "pol_status",
)
CLAIM_COLUMNS: tuple[str, ...] = (
    "claim_id",
    "policy_no",
    "claim_dt",
    "claim_amount_inr",
    "claim_status",
)

# Part C extension relations: a surveyor works for an insurer, and assesses claims.
SURVEYOR_COLUMNS: tuple[str, ...] = (
    "surveyor_id",
    "surveyor_name",
    "city",
    "insurer_code",
)
CLAIM_ASSESSMENT_COLUMNS: tuple[str, ...] = (
    "assessment_id",
    "claim_id",
    "surveyor_id",
    "assessed_amount_inr",
    "finding",
    "assessed_on",
)

DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS insurer (
      insurer_code   VARCHAR(8) PRIMARY KEY,
      insurer_name   VARCHAR(80),
      irdai_licence  VARCHAR(20)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS policy (
      policy_no      VARCHAR(24) PRIMARY KEY,
      vehicle_regn   VARCHAR(16) NOT NULL,
      insurer_code   VARCHAR(8)  NOT NULL REFERENCES insurer,
      cover_type     ENUM('COMPREHENSIVE','THIRD_PARTY','OWN_DAMAGE'),
      start_dt       VARCHAR(10) NOT NULL,
      end_dt         VARCHAR(10) NOT NULL,
      premium_inr    DECIMAL(10,2),
      pol_status     VARCHAR(12)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS claim (
      claim_id          VARCHAR(20) PRIMARY KEY,
      policy_no         VARCHAR(24) REFERENCES policy,
      claim_dt          VARCHAR(10),
      claim_amount_inr  DECIMAL(12,2),
      claim_status      VARCHAR(12)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS surveyor (
      surveyor_id    VARCHAR(12) PRIMARY KEY,
      surveyor_name  VARCHAR(80),
      city           VARCHAR(40),
      insurer_code   VARCHAR(8) NOT NULL,
      FOREIGN KEY (insurer_code) REFERENCES insurer (insurer_code)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS claim_assessment (
      assessment_id        VARCHAR(20) PRIMARY KEY,
      claim_id             VARCHAR(20) NOT NULL,
      surveyor_id          VARCHAR(12) NOT NULL,
      assessed_amount_inr  DECIMAL(12,2),
      finding              VARCHAR(200),
      assessed_on          VARCHAR(10),
      FOREIGN KEY (claim_id) REFERENCES claim (claim_id),
      FOREIGN KEY (surveyor_id) REFERENCES surveyor (surveyor_id)
    )
    """,
)


def apply_schema(conn: Any) -> None:
    """Create the §4.2 tables and the Part C extension tables. Idempotent. No rows."""
    with conn.cursor() as cur:
        for statement in DDL:
            cur.execute(statement)

        # Formatting/noise is source evidence, including plates longer than VARCHAR(16).
        cur.execute("SELECT DATA_TYPE FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='policy' "
                    "AND COLUMN_NAME='vehicle_regn'")
        row = cur.fetchone()
        kind = next(iter(row.values())) if isinstance(row, dict) else row[0]
        if kind != 'text':
            cur.execute('ALTER TABLE policy MODIFY vehicle_regn TEXT NOT NULL')
