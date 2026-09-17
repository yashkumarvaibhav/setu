"""Role isolation and restart preservation in the portable demo runtime."""

import shutil
from pathlib import Path

import pytest

from manage.container import initialize_source, prepare
from manage.errors import ManagerError
from manage.setup import GUI_ENV_KEYS, _configuration_values, role_configuration

APP = Path(__file__).resolve().parents[2]


def environment() -> dict[str, str]:
    env = _configuration_values("demo-operator", "demo-test-operator-passphrase")
    env.update({f"SETU_{source}_IP": "10.1.1.2"
                for source in ("ANPR", "THEFT", "INSURANCE", "RTO", "MORTH")})
    return env


def test_main_has_no_database_credentials() -> None:
    assert set(role_configuration("main", environment())) == GUI_ENV_KEYS


def test_source_does_not_receive_another_sources_actual_credentials() -> None:
    env = environment()
    insurance = role_configuration("insurance", env)
    assert insurance["SETU_INSURANCE_PASSWORD"] == env["SETU_INSURANCE_PASSWORD"]
    assert insurance["SETU_RTO_PASSWORD"] != env["SETU_RTO_PASSWORD"]
    assert not set(insurance) & GUI_ENV_KEYS
    rto = role_configuration("rto", env)
    assert rto["SETU_RTO_PASSWORD"] == env["SETU_RTO_PASSWORD"]
    assert rto["SETU_INSURANCE_PASSWORD"] != env["SETU_INSURANCE_PASSWORD"]


def test_main_missing_auth_is_refused() -> None:
    with pytest.raises(ManagerError, match="configure"):
        role_configuration("main", {})


def test_source_restart_preserves_cases_and_missing_marker_refuses_reset(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, "morth", environment())
    assert (tmp_path / ".env").stat().st_mode & 0o777 == 0o600
    initialize_source(tmp_path, "morth")
    assert (tmp_path / "var/morth.initialized").exists()
    files = {p: p.read_bytes() for p in (tmp_path / "var/db/morth").rglob("*") if p.is_file()}
    initialize_source(tmp_path, "morth")
    assert all(p.read_bytes() == content for p, content in files.items())
    (tmp_path / "var/morth.initialized").unlink()
    with pytest.raises(ManagerError, match="refusing to reseed"):
        initialize_source(tmp_path, "morth")
    assert all(p.read_bytes() == content for p, content in files.items())
