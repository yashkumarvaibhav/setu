"""Credentials and store paths. The only module that reads `.env` (`ARCHITECTURE.md` §6).

The mediator never imports this. Each of the five source packages reads the slice
it owns; `provision` reads the admin slice to create roles that do not yet exist.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from runtime_config import RuntimeConfigError, load_runtime_values

IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

_DEFAULTS: Final[dict[str, str]] = {
    "SETU_PG_ADMIN_USER": "setu_admin",
    "SETU_PG_ADMIN_DATABASE": "setu_admin",
    "SETU_PG_HOST": "127.0.0.1",
    "SETU_PG_PORT": "7106",
    "SETU_MARIADB_HOST": "127.0.0.1",
    "SETU_MARIADB_PORT": "7107",
    "SETU_RTO_USER": "setu_rto",
    "SETU_RTO_DATABASE": "setu_rto",
    "SETU_INSURANCE_USER": "setu_insurance",
    "SETU_INSURANCE_DATABASE": "setu_insurance",
    "SETU_ANPR_PATH": "var/db/anpr.sqlite",
    "SETU_THEFT_PATH": "var/db/theft.sqlite",
    "SETU_MORTH_PATH": "var/db/morth",
}
_SECRET_KEYS: Final[frozenset[str]] = frozenset(
    {
        "SETU_PG_ADMIN_PASSWORD",
        "SETU_MARIADB_ROOT_PASSWORD",
        "SETU_RTO_PASSWORD",
        "SETU_INSURANCE_PASSWORD",
    }
)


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


def load_settings(app_root: Path) -> Settings:
    """Public defaults plus required per-install secrets from private `.env`."""
    values = dict(_DEFAULTS)
    try:
        values.update(load_runtime_values(app_root, _DEFAULTS.keys() | _SECRET_KEYS))
    except RuntimeConfigError as exc:
        raise SettingsError(str(exc)) from exc
    missing = [key for key in sorted(_SECRET_KEYS) if not values.get(key, "").strip()]
    if missing:
        raise SettingsError(
            "missing database configuration: "
            + ", ".join(missing)
            + "; run bin/setu configure"
        )
    for key in _SECRET_KEYS:
        if len(values[key]) < 20:
            raise SettingsError(f"{key} must contain at least 20 characters")
    pairs = (
        ("SETU_PG_ADMIN_PASSWORD", "SETU_PG_ADMIN_USER"),
        ("SETU_PG_ADMIN_PASSWORD", "SETU_PG_ADMIN_DATABASE"),
        ("SETU_RTO_PASSWORD", "SETU_RTO_USER"),
        ("SETU_RTO_PASSWORD", "SETU_RTO_DATABASE"),
        ("SETU_INSURANCE_PASSWORD", "SETU_INSURANCE_USER"),
        ("SETU_INSURANCE_PASSWORD", "SETU_INSURANCE_DATABASE"),
    )
    for secret_key, public_key in pairs:
        if values[secret_key].casefold() == values[public_key].casefold():
            raise SettingsError(f"{secret_key} must differ from {public_key}")
    held_secrets = [values[key] for key in sorted(_SECRET_KEYS)]
    if len(set(held_secrets)) != len(held_secrets):
        raise SettingsError("database credentials must be independent values")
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
