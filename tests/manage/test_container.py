"""Role isolation and restart preservation in the portable demo runtime."""

import shutil
from pathlib import Path

import httpx
import pytest

from common.health import HealthResponse, ServiceStatus
from common.vocabulary import StorageEngine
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


def test_reload_request_times_out_rather_than_hanging_the_operator(tmp_path: Path) -> None:
    """Nothing is supervising this tree, so the request can never be acted on."""
    from manage.container import RELOAD_FLAG, reload_mediator

    with pytest.raises(ManagerError, match="did not act on the mediator reload"):
        reload_mediator(tmp_path, timeout_s=0.5)
    # The request is left on disk for a supervisor that may yet arrive.
    assert (tmp_path / RELOAD_FLAG).is_file()


def test_nothing_is_built_until_every_registry_is_attached(tmp_path: Path) -> None:
    """A four-source snapshot would compile mappings indistinguishable from a real set."""
    import shutil

    from manage.attach import attach
    from manage.container import finalize_if_ready, prepare
    from match.snapshot import MANIFEST, SNAPSHOT_RELATIVE

    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, "main", environment())

    def answered(request: httpx.Request) -> httpx.Response:
        source = {7101: "anpr", 7102: "insurance", 7103: "rto",
                  7104: "theft", 7105: "morth"}[request.url.port or 0]
        return httpx.Response(200, content=HealthResponse(
            source_id=source, status=ServiceStatus.HEALTHY, engine=StorageEngine.SQLITE,
            database=source, schema_version="1", server_time="2026-09-17T09:00:00Z",
        ).model_dump_json().encode())

    with httpx.Client(transport=httpx.MockTransport(answered)) as client:
        for source in ("anpr", "insurance", "rto", "theft"):
            attach(tmp_path, source, "10.20.30.12", client=client)
    finalize_if_ready(tmp_path)
    assert not (tmp_path / SNAPSHOT_RELATIVE / MANIFEST).exists()
