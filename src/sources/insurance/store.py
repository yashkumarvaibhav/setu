"""MariaDB store for `insurance`. This module never opens rto, anpr, theft or morth."""

from __future__ import annotations

import time
from typing import Any, Literal

import pymysql  # type: ignore[import-untyped]
from pymysql.cursors import DictCursor  # type: ignore[import-untyped]

from sources.settings import Settings, sql_ident

from .schema import apply_schema

Outcome = Literal["created", "already_present"]


def _connect_root(settings: Settings, *, timeout_s: float = 45.0) -> Any:
    deadline = time.monotonic() + timeout_s
    last: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            return pymysql.connect(
                host=settings.mariadb_host,
                port=settings.mariadb_port,
                user="root",
                password=settings.mariadb_root_password,
                autocommit=True,
                charset="utf8mb4",
                connect_timeout=5,
            )
        except pymysql.err.OperationalError as exc:
            last = exc
            time.sleep(0.5)
    raise RuntimeError(f"insurance: could not reach MariaDB root: {last}") from last


def connect(settings: Settings, *, timeout_s: float = 15.0) -> Any:
    """Open this source as the insurance role. Never opens rto or the other stores."""
    deadline = time.monotonic() + timeout_s
    last: BaseException | None = None
    while time.monotonic() < deadline:
        try:
            return pymysql.connect(
                host=settings.mariadb_host,
                port=settings.mariadb_port,
                user=settings.insurance_user,
                password=settings.insurance_password,
                database=settings.insurance_database,
                charset="utf8mb4",
                autocommit=False,
                cursorclass=DictCursor,
                connect_timeout=5,
            )
        except pymysql.err.OperationalError as exc:
            last = exc
            time.sleep(0.3)
    raise RuntimeError(f"insurance: application user cannot log in: {last}") from last


def _database_exists(conn: Any, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = %s",
            (name,),
        )
        return cur.fetchone() is not None


def _user_exists(conn: Any, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM mysql.user WHERE User = %s AND Host = %s", (name, "%"))
        return cur.fetchone() is not None


def ensure(settings: Settings) -> Outcome:
    """Create user and database `setu_insurance` inside our container, or leave them."""
    user = sql_ident(settings.insurance_user)
    database = sql_ident(settings.insurance_database)
    conn = _connect_root(settings)
    try:
        had_user = _user_exists(conn, user)
        had_db = _database_exists(conn, database)
        with conn.cursor() as cur:
            if not had_db:
                cur.execute(f"CREATE DATABASE `{database}`")
            if not had_user:
                cur.execute(
                    f"CREATE USER '{user}'@'%%' IDENTIFIED BY %s",
                    (settings.insurance_password,),
                )
            else:
                cur.execute(
                    f"ALTER USER '{user}'@'%%' IDENTIFIED BY %s",
                    (settings.insurance_password,),
                )
            cur.execute(f"GRANT ALL PRIVILEGES ON `{database}`.* TO '{user}'@'%'")
            cur.execute("FLUSH PRIVILEGES")
    finally:
        conn.close()
    app = connect(settings)
    try:
        apply_schema(app)
        app.commit()
    finally:
        app.close()
    if had_user and had_db:
        return "already_present"
    return "created"


def drop(settings: Settings) -> None:
    """Drop the insurance database and user. Does not drop any other schema on the engine."""
    user = sql_ident(settings.insurance_user)
    database = sql_ident(settings.insurance_database)
    conn = _connect_root(settings)
    try:
        had_db = _database_exists(conn, database)
        had_user = _user_exists(conn, user)
        with conn.cursor() as cur:
            if had_db:
                cur.execute(f"DROP DATABASE `{database}`")
            if had_user:
                cur.execute(f"DROP USER IF EXISTS '{user}'@'%'")
            cur.execute("FLUSH PRIVILEGES")
    finally:
        conn.close()


def database_exists(settings: Settings, name: str) -> bool:
    ident = sql_ident(name)
    conn = _connect_root(settings)
    try:
        return _database_exists(conn, ident)
    finally:
        conn.close()


def create_database(settings: Settings, name: str) -> None:
    """Test helper: create an unrelated database on this engine, not a source."""
    ident = sql_ident(name)
    conn = _connect_root(settings)
    try:
        if not _database_exists(conn, ident):
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE `{ident}`")
    finally:
        conn.close()
