"""Credentials and store paths. The only module that reads `.env` (`ARCHITECTURE.md` §6).

The mediator never imports this. Each of the five source packages reads the slice
it owns; `provision` reads the admin slice to create roles that do not yet exist.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

ENV_EXAMPLE: Final[str] = ".env.example"
ENV_FILE: Final[str] = ".env"
IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

_DEFAULTS: Final[dict[str, str]] = {
    "SETU_PG_ADMIN_USER": "setu",
    "SETU_PG_ADMIN_PASSWORD": "",
    "SETU_PG_ADMIN_DATABASE": "setu",
    "SETU_PG_HOST": "127.0.0.1",
    "SETU_PG_PORT": "7106",
    "SETU_MARIADB_ROOT_PASSWORD": "",
    "SETU_MARIADB_HOST": "127.0.0.1",
    "SETU_MARIADB_PORT": "7107",
    "SETU_RTO_USER": "setu_rto",
    "SETU_RTO_PASSWORD": "",
    "SETU_RTO_DATABASE": "setu_rto",
    "SETU_INSURANCE_USER": "setu_insurance",
    "SETU_INSURANCE_PASSWORD": "",
    "SETU_INSURANCE_DATABASE": "setu_insurance",
    "SETU_ANPR_PATH": "var/db/anpr.sqlite",
    "SETU_THEFT_PATH": "var/db/theft.sqlite",
    "SETU_MORTH_PATH": "var/db/morth",
}


class SettingsError(RuntimeError):
    """A credential file or identifier is unusable."""


@dataclass(frozen=True)
class Settings:
    """Five isolated stores plus the two container-admin logins used to create them."""

    pg_admin_user: str
    pg_admin_password: str
    pg_admin_database: str
    pg_host: str
    pg_port: int
    rto_user: str
    rto_password: str
    rto_database: str
    mariadb_root_password: str
    mariadb_host: str
    mariadb_port: int
    insurance_user: str
    insurance_password: str
    insurance_database: str
    anpr_relpath: str
    theft_relpath: str
    morth_relpath: str

    def anpr_file(self, app_root: Path) -> Path:
        return (app_root / self.anpr_relpath).resolve()

    def theft_file(self, app_root: Path) -> Path:
        return (app_root / self.theft_relpath).resolve()

    def morth_dir(self, app_root: Path) -> Path:
        return (app_root / self.morth_relpath).resolve()


def sql_ident(name: str) -> str:
    """Refuse anything that is not a conservative unquoted identifier."""
    if not IDENT_RE.fullmatch(name):
        raise SettingsError(f"refusing to use {name!r} as a SQL identifier")
    return name


def parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            raise SettingsError(f"malformed env line: {raw!r}")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _overlay(base: Mapping[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    merged = dict(base)
    for key, value in extra.items():
        if key in _DEFAULTS:
            merged[key] = value
    return merged


def load_settings(app_root: Path) -> Settings:
    """Defaults, then `.env` if present, then process environment."""
    values = dict(_DEFAULTS)
    env_path = app_root / ENV_FILE
    if env_path.is_file():
        values = _overlay(values, parse_env_file(env_path.read_text(encoding="utf-8")))
    values = _overlay(values, os.environ)
    return Settings(
        pg_admin_user=sql_ident(values["SETU_PG_ADMIN_USER"]),
        pg_admin_password=values["SETU_PG_ADMIN_PASSWORD"],
        pg_admin_database=sql_ident(values["SETU_PG_ADMIN_DATABASE"]),
        pg_host=values["SETU_PG_HOST"],
        pg_port=int(values["SETU_PG_PORT"]),
        rto_user=sql_ident(values["SETU_RTO_USER"]),
        rto_password=values["SETU_RTO_PASSWORD"],
        rto_database=sql_ident(values["SETU_RTO_DATABASE"]),
        mariadb_root_password=values["SETU_MARIADB_ROOT_PASSWORD"],
        mariadb_host=values["SETU_MARIADB_HOST"],
        mariadb_port=int(values["SETU_MARIADB_PORT"]),
        insurance_user=sql_ident(values["SETU_INSURANCE_USER"]),
        insurance_password=values["SETU_INSURANCE_PASSWORD"],
        insurance_database=sql_ident(values["SETU_INSURANCE_DATABASE"]),
        anpr_relpath=values["SETU_ANPR_PATH"],
        theft_relpath=values["SETU_THEFT_PATH"],
        morth_relpath=values["SETU_MORTH_PATH"],
    )


def ensure_env_file(app_root: Path) -> Path:
    """Create `.env` from the committed example if the operator has not got one yet."""
    dest = app_root / ENV_FILE
    if dest.is_file():
        return dest
    example = app_root / ENV_EXAMPLE
    if not example.is_file():
        raise SettingsError(f"missing {example}")
    dest.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    return dest
