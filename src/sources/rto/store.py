"""PostgreSQL store for `rto`. This module never opens insurance, anpr, theft or morth."""

from __future__ import annotations

import time
from typing import Any, Literal

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from sources.settings import Settings, sql_ident

from .schema import apply_schema

Outcome = Literal["created", "already_present"]


def _admin_conninfo(settings: Settings) -> str:
    return (
        f"host={settings.pg_host} port={settings.pg_port} "
        f"user={settings.pg_admin_user} password={settings.pg_admin_password} "
        f"dbname={settings.pg_admin_database} connect_timeout=5"
    )


def _app_conninfo(settings: Settings) -> str:
    return (
        f"host={settings.pg_host} port={settings.pg_port} "
        f"user={settings.rto_user} password={settings.rto_password} "
        f"dbname={settings.rto_database} connect_timeout=5"
    )


def connect(settings: Settings, *, timeout_s: float = 15.0) -> Any:
    """Open this source as the rto role. Never opens insurance, anpr, theft or morth."""
    deadline = time.monotonic() + timeout_s
    last: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            return psycopg.connect(_app_conninfo(settings), row_factory=dict_row)
        except psycopg.OperationalError as exc:
            last = exc
            time.sleep(0.3)
    raise RuntimeError(f"rto: application role cannot log in: {last}") from last


def _connect_admin(settings: Settings, *, timeout_s: float = 30.0) -> Any:
    deadline = time.monotonic() + timeout_s
    last: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            return psycopg.connect(_admin_conninfo(settings), autocommit=True)
        except psycopg.OperationalError as exc:
            last = exc
            time.sleep(0.4)
    raise RuntimeError(f"rto: could not reach PostgreSQL admin: {last}") from last


def _role_exists(conn: Any, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    return row is not None


def _database_exists(conn: Any, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    return row is not None


def ensure(settings: Settings) -> Outcome:
    """Create database `setu_rto` and its role inside our container, or leave them."""
    user = sql_ident(settings.rto_user)
    database = sql_ident(settings.rto_database)
    with _connect_admin(settings) as conn:
        had_role = _role_exists(conn, user)
        had_db = _database_exists(conn, database)
        if not had_role:
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(user),
                    sql.Literal(settings.rto_password),
                )
            )
        else:
            conn.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(user),
                    sql.Literal(settings.rto_password),
                )
            )
        if not had_db:
            conn.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(database),
                    sql.Identifier(user),
                )
            )
        elif had_role:
            # Converge grants if a previous run created the database first.
            conn.execute(
                sql.SQL("GRANT ALL ON DATABASE {} TO {}").format(
                    sql.Identifier(database),
                    sql.Identifier(user),
                )
            )
    _verify_app_login(settings)
    app = connect(settings)
    try:
        apply_schema(app)
        app.commit()
    finally:
        app.close()
    if had_role and had_db:
        return "already_present"
    return "created"


def drop(settings: Settings) -> None:
    """Drop the rto database and role. Does not drop any other database on the engine."""
    user = sql_ident(settings.rto_user)
    database = sql_ident(settings.rto_database)
    with _connect_admin(settings) as conn:
        if _database_exists(conn, database):
            conn.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database))
            )
        if _role_exists(conn, user):
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(user)))


def database_exists(settings: Settings, name: str) -> bool:
    with _connect_admin(settings) as conn:
        return _database_exists(conn, sql_ident(name))


def create_database(settings: Settings, name: str) -> None:
    """Test helper: create an unrelated database on this engine, not a source."""
    ident = sql_ident(name)
    with _connect_admin(settings) as conn:
        if not _database_exists(conn, ident):
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(ident)))


def _verify_app_login(settings: Settings) -> None:
    deadline = time.monotonic() + 15.0
    last: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(_app_conninfo(settings), autocommit=True) as conn:
                conn.execute("SELECT 1")
            return
        except psycopg.OperationalError as exc:
            last = exc
            time.sleep(0.3)
    raise RuntimeError(f"rto: application role cannot log in: {last}") from last
