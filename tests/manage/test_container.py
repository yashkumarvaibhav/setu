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


def _connecting_root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, "main", environment())
    return tmp_path


def _registry_client(source: str, accepted_key: str) -> httpx.Client:
    """A registry that answers /health and honours exactly one write key."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, content=HealthResponse(
                source_id=source, status=ServiceStatus.HEALTHY, engine=StorageEngine.MARIADB,
                database=source, schema_version="1", server_time="2026-09-17T09:00:00Z",
            ).model_dump_json().encode())
        assert request.url.path == "/write-access"
        if request.headers.get("X-Setu-Write-Key") == accepted_key:
            return httpx.Response(200, json={"source_id": source, "write_access": True})
        return httpx.Response(403)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_connect_with_the_registrys_key_attaches_with_write_access(tmp_path: Path) -> None:
    """The one-command join must not leave the operator to paste a key into the GUI."""
    from common.source_access import stored_key
    from manage.container import connect_registry

    root = _connecting_root(tmp_path)
    key = "k" * 43
    with _registry_client("morth", key) as client:
        line = connect_registry(root, "morth", "10.20.30.15", key, client=client)
    assert "write access configured" in line
    assert "10.20.30.15:7105" in line
    assert stored_key(root, "morth", "http://10.20.30.15:7105") == key
    assert key not in line


def test_connect_with_a_wrong_key_attaches_read_only_and_says_so(tmp_path: Path) -> None:
    from common.source_access import stored_key
    from manage.container import connect_registry

    root = _connecting_root(tmp_path)
    with _registry_client("morth", "k" * 43) as client:
        line = connect_registry(root, "morth", "10.20.30.15", "w" * 43, client=client)
    assert "write key rejected: read-only" in line
    assert stored_key(root, "morth", "http://10.20.30.15:7105") is None


def test_connect_reads_the_key_from_stdin_never_from_arguments() -> None:
    import io

    from manage.container import parse_connect

    key = "k" * 43
    piped = parse_connect(["connect", "morth", "10.0.0.5", "--key-stdin"], io.StringIO(key + "\n"))
    assert piped == ("morth", "10.0.0.5", key)
    keyless = parse_connect(["connect", "morth", "10.0.0.5"], io.StringIO(key))
    assert keyless == ("morth", "10.0.0.5", "")
    # A key typed as a bare argument is refused rather than accepted into the process list.
    with pytest.raises(ManagerError, match="usage: connect"):
        parse_connect(["connect", "morth", "10.0.0.5", key], io.StringIO(""))


def test_generated_operator_login_works_and_is_never_stored_in_clear(tmp_path: Path) -> None:
    """Unattended setup: runtime.env holds a hash; the passphrase exists only as the return."""
    from gui.auth import OperatorAuth
    from manage.setup import ConfigurationError, configure_container_generated
    from runtime_config import parse_env_file

    password = configure_container_generated(tmp_path, "admin")
    text = (tmp_path / "runtime.env").read_text()
    assert password not in text
    assert not (tmp_path / ".env").exists()
    auth = OperatorAuth.from_mapping(parse_env_file(text))
    assert auth.accepted("admin", password)
    assert not auth.accepted("admin", password + "x")
    with pytest.raises(ConfigurationError, match="already exists"):
        configure_container_generated(tmp_path, "admin")


def test_connect_without_a_key_is_read_only(tmp_path: Path) -> None:
    from manage.container import connect_registry

    root = _connecting_root(tmp_path)
    with _registry_client("theft", "k" * 43) as client:
        line = connect_registry(root, "theft", "10.20.30.11", client=client)
    assert line.endswith("read-only")
    assert "rejected" not in line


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
