"""A coordinator hosts RTO only and reaches the other registries by explicit URLs."""

from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from common.result import Answered, NoResponse
from common.vocabulary import WireFormat
from manage.cli import main
from manage.config import default_registry
from manage.engines import EngineStatus, engines_stop, engines_up
from manage.errors import ManagerError
from manage.manager import Manager
from manage.probe import HealthSnapshot
from mediator.catalog import SourceCatalog, load_registrations
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.serialize import SERIALIZERS, Envelope

APP = Path(__file__).resolve().parents[2]


@pytest.fixture
def host(tmp_path: Path) -> Path:
    config = tmp_path / "config"
    config.mkdir()
    (config / "services.toml").write_text((APP / "config/services.toml").read_text())
    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    (config / "services.local.toml").write_text('''
[services.anpr]
local = false
base_url = "http://100.80.0.2:7101"
budget_ms = 5000
[services.insurance]
local = false
base_url = "http://100.80.0.3:7102"
[services.theft]
local = false
base_url = "http://100.80.0.4:7104"
[services.morth]
local = false
base_url = "https://registry.example.test/morth/"
''')
    return tmp_path


def test_catalog_and_manager_use_the_same_per_host_addresses(host: Path) -> None:
    registry = default_registry(host)
    sources = {r.source_id: r for r in load_registrations(host)}
    assert len(sources) == 5
    for name, source in sources.items():
        assert source.base_url == registry.get(name).url(registry.bind)
    assert sources["rto"].base_url == "http://127.0.0.1:7103"
    assert sources["anpr"].base_url == "http://100.80.0.2:7101"
    assert sources["anpr"].budget_ms == 5000
    assert sources["morth"].url("/query") == "https://registry.example.test/morth/query"


def test_only_local_services_and_postgres_are_managed(
    host: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    up, down, start, stop = Mock(), Mock(), Mock(), Mock()
    monkeypatch.setattr("manage.manager.require_configuration", Mock())
    monkeypatch.setattr("manage.manager.engines_up", up)
    monkeypatch.setattr("manage.manager.engines_stop", down)
    monkeypatch.setattr("manage.manager.stop_process", stop)
    manager = Manager(host)
    monkeypatch.setattr(manager, "start", start)
    manager.up()
    assert [call.args[0] for call in start.call_args_list] == ["mediator", "rto", "gui"]
    up.assert_called_once_with(host, services=("postgres",))
    manager.down()
    assert [call.args[1].name for call in stop.call_args_list] == ["gui", "rto", "mediator"]
    down.assert_called_once_with(host, services=("postgres",))


def test_explicit_remote_start_stop_cannot_touch_a_local_process(host: Path) -> None:
    manager = Manager(host, engines=False)
    for action in (manager.start, manager.stop):
        with pytest.raises(ManagerError, match="remote"):
            action("insurance")


def test_remote_health_is_probed_without_a_local_pid(
    host: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    health = Mock(return_value=HealthSnapshot(True, "HEALTHY", "SQLITE", "anpr", (), ""))
    monkeypatch.setattr("manage.manager.fetch_health", health)
    manager = Manager(host, engines=False)
    result = manager._runtime_one(manager.registry.get("anpr"))
    assert result.pid is None and result.health == "HEALTHY"
    health.assert_called_once_with("http://100.80.0.2:7101/health", timeout_s=0.6)


def test_remote_descriptor_and_outage_never_fall_back_to_local(host: Path) -> None:
    urls = []
    available = True
    def handle(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if not available:
            raise httpx.ConnectError("peer offline", request=request)
        body = SERIALIZERS[WireFormat.JSON].render(
            Envelope("anpr", "1", "2026-09-04T00:00:00Z"), ANPR
        )
        return httpx.Response(200, content=body, headers={"content-type": "application/json"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        catalog = SourceCatalog.from_app(host, client=client)
        assert isinstance(catalog.fetch_descriptor("anpr"), Answered)
        available = False
        assert isinstance(catalog.fetch_descriptor("anpr"), NoResponse)
    assert urls == ["http://100.80.0.2:7101/descriptor"] * 2


@pytest.mark.parametrize("settings", [
    '[services.insurance]\nlocal = false\n',
    '[services.insurance]\nlocal = "false"\n',
    '[services.insurance]\nbase_url = "file:///tmp/test"\n',
    '[services.insurance]\nbase_url = "' + "http://" + 'user:password@host:7102"\n',
    '[services.insurance]\nbase_url = "http://host:99999"\n',
    '[services.unknown]\nlocal = false\n',
    '[services.gui]\nlocal = false\nbase_url = "http://host:7200"\n',
])
def test_bad_overrides_fail_before_using_local_fallback(host: Path, settings: str) -> None:
    (host / "config/services.local.toml").write_text(settings)
    with pytest.raises(ValueError):
        load_registrations(host)
    with pytest.raises(ValueError):
        default_registry(host)


@pytest.mark.parametrize("command", ["seed", "provision", "teardown", "inspect", "diagrams"])
def test_whole_install_commands_refuse_remote_deployments(host: Path, command: str) -> None:
    args = ["--root", str(host), command]
    if command == "inspect":
        args.append("ZZ0AAA0001")
    assert main(args) != 0


def test_local_wrapper_listen_host_is_separate_from_remote_urls(host: Path) -> None:
    with (host / "config/services.local.toml").open("a") as out:
        out.write('\n[services.rto]\nhost = "100.80.0.1"\n')
    manager = Manager(host, engines=False)
    rto = manager.registry.get("rto")
    assert manager.command_for(rto)[-2:] == ["--host", "100.80.0.1"]
    assert rto.url(manager.registry.bind) == "http://100.80.0.1:7103"
    assert manager.registry.get("mediator").url(manager.registry.bind) == "http://127.0.0.1:7100"


def test_compose_only_starts_and_stops_selected_engines(
    host: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Mock()
    monkeypatch.setattr("manage.engines._run", run)
    monkeypatch.setattr("manage.engines.engines_status", lambda root: (
        EngineStatus("postgres", 7106, True, "healthy"),
    ))
    engines_up(host, services=("postgres",))
    engines_stop(host, services=("postgres",))
    assert run.call_args_list[0].args[0][-3:] == ["up", "-d", "postgres"]
    assert run.call_args_list[1].args[0][-2:] == ["stop", "postgres"]
    count = run.call_count
    engines_up(host, services=())
    engines_stop(host, services=())
    assert run.call_count == count
