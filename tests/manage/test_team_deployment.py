"""Each member controls only their assigned processes, engines, and stores."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from manage.config import default_registry
from manage.deployment import ROLE_SOURCES, join_team
from manage.errors import ManagerError
from manage.local_stores import seed_local
from manage.manager import Manager
from mediator.catalog import load_registrations

APP = Path(__file__).resolve().parents[2]
PEERS = {
    "yash": "100.80.0.1",
    "pinaksh": "100.80.0.2",
    "harsha": "100.80.0.3",
    "priyanshu": "100.80.0.4",
}


def clone(root: Path) -> Path:
    (root / "config").mkdir(parents=True)
    (root / "config/services.toml").write_text((APP / "config/services.toml").read_text())
    return root


@pytest.mark.parametrize("role", ROLE_SOURCES)
def test_each_role_starts_and_stops_only_owned_services(
    tmp_path: Path,
    role: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = clone(tmp_path)
    join_team(root, role, PEERS)
    manager = Manager(root)
    start, stop, engines_up, engines_stop = Mock(), Mock(), Mock(), Mock()
    monkeypatch.setattr(manager, "start", start)
    monkeypatch.setattr("manage.manager.stop_process", stop)
    monkeypatch.setattr("manage.manager.engines_up", engines_up)
    monkeypatch.setattr("manage.manager.engines_stop", engines_stop)
    monkeypatch.setattr("manage.manager.require_configuration", Mock())
    manager.up()
    expected = set(ROLE_SOURCES[role]) | ({"gui", "mediator"} if role == "yash" else set())
    assert {call.args[0] for call in start.call_args_list} == expected
    manager.down()
    assert {call.args[1].name for call in stop.call_args_list} == expected
    engines = {"yash": (), "pinaksh": ("mariadb",), "harsha": ("postgres",), "priyanshu": ()}
    engines_up.assert_called_once_with(root, services=engines[role])
    engines_stop.assert_called_once_with(root, services=engines[role])
    sources = {item.source_id: item.base_url for item in load_registrations(root)}
    assert sources["anpr"] == "http://100.80.0.1:7101"
    assert sources["theft"] == "http://100.80.0.1:7104"
    assert sources["insurance"] == "http://100.80.0.2:7102"
    assert sources["rto"] == "http://100.80.0.3:7103"
    assert sources["morth"] == "http://100.80.0.4:7105"
    for source in ROLE_SOURCES[role]:
        assert manager.command_for(manager.registry.get(source))[-2:] == ["--host", PEERS[role]]
    if role == "yash":
        for name in ("gui", "mediator"):
            assert (
                manager.registry.get(name)
                .url(manager.registry.bind)
                .startswith("http://127.0.0.1:")
            )
    else:
        other = Manager(root)
        with pytest.raises(ManagerError, match="disabled"):
            other.start("gui")
        assert other._runtime_one(other.registry.get("gui")).health == "NOT_HOSTED"


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "0.0.0.0", "8.8.8.8", "http://host:1234", "REPLACE_HOST", "224.0.0.1", "::1"],
)
def test_invalid_peer_does_not_write_config(tmp_path: Path, address: str) -> None:
    root = clone(tmp_path)
    with pytest.raises(ManagerError):
        join_team(root, "yash", PEERS | {"harsha": address})
    assert not (root / "config/services.local.toml").exists()


def test_join_requires_four_distinct_machines(tmp_path: Path) -> None:
    root = clone(tmp_path)
    with pytest.raises(ManagerError, match="different machine"):
        join_team(root, "yash", PEERS | {"harsha": PEERS["pinaksh"]})


def test_join_is_idempotent_and_changes_require_explicit_replace(tmp_path: Path) -> None:
    root = clone(tmp_path)
    path = join_team(root, "yash", PEERS)
    before = path.read_bytes()
    assert join_team(root, "yash", PEERS) == path
    with pytest.raises(ManagerError, match="already exists"):
        join_team(root, "harsha", PEERS)
    assert path.read_bytes() == before
    join_team(root, "harsha", PEERS, replace=True)
    assert not default_registry(root).get("gui").enabled


def test_join_cannot_hide_running_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = clone(tmp_path)
    running = root / "var/run"
    running.mkdir(parents=True)
    (running / "gui.pid").write_text("1234")
    monkeypatch.setattr("manage.deployment.pid_alive", lambda pid: True)
    with pytest.raises(ManagerError, match="down"):
        join_team(root, "pinaksh", PEERS)
    assert not (root / "config/services.local.toml").exists()


@pytest.mark.parametrize("role", ROLE_SOURCES)
def test_seed_local_never_opens_a_teammates_store(
    tmp_path: Path,
    role: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = clone(tmp_path)
    join_team(root, role, PEERS)
    registry = default_registry(root)
    monkeypatch.setattr("sources.generator.emit_corpus", Mock())
    monkeypatch.setattr("sources.settings.load_settings", Mock())
    up = Mock()
    monkeypatch.setattr("manage.local_stores.engines_up", up)
    loaders = {name: Mock(return_value=name) for names in ROLE_SOURCES.values() for name in names}
    for name, loader in loaders.items():
        monkeypatch.setattr(f"sources.{name}.load.load_app", loader)
    seed_local(root, registry, confirmed=True)
    for name, loader in loaders.items():
        assert loader.call_count == int(name in ROLE_SOURCES[role])
    with pytest.raises(ManagerError, match="--yes"):
        seed_local(root, registry, confirmed=False)


def test_json_and_sqlite_roles_do_not_need_docker_for_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = clone(tmp_path)
    join_team(root, "priyanshu", PEERS)
    status = Mock(side_effect=AssertionError("Docker not installed"))
    monkeypatch.setattr("manage.manager.engines_status", status)
    assert Manager(root)._engine_lines() == []
    status.assert_not_called()


def test_seed_local_refuses_live_wrappers_before_any_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = clone(tmp_path)
    join_team(root, "priyanshu", PEERS)
    registry = default_registry(root)
    directory = root / "var/run"
    directory.mkdir(parents=True)
    (directory / "morth.pid").write_text("1234")
    monkeypatch.setattr("manage.procs.pid_alive", lambda pid: True)
    emit = Mock(side_effect=AssertionError("must not regenerate while running"))
    monkeypatch.setattr("sources.generator.emit_corpus", emit)
    with pytest.raises(ManagerError, match="down"):
        seed_local(root, registry, confirmed=True)
    emit.assert_not_called()


def test_count_rebuild_calls_authenticated_http_not_source_loaders(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from common.apitoken import HEADER
    from manage import maintenance

    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"fresh": True})

    real_client = httpx.Client
    monkeypatch.setattr(maintenance, "api_token", lambda root: "test-token")
    monkeypatch.setattr(
        maintenance.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    result = maintenance.rebuild_counts(tmp_path, "http://mediator")
    assert seen[0].url.path == "/matview/refresh"
    assert seen[0].headers[HEADER] == "test-token"
    assert b'"mode":"rebuild"' in seen[0].content
    assert "true" in result


@pytest.mark.parametrize(
    "settings",
    [
        "[services.anpr]\nenabled = false\n",
        '[services.gui]\nenabled = "false"\n',
        "[services.insurance]\nbudget_ms = 0\n",
        "[services.insurance]\nbudget_ms = true\n",
    ],
)
def test_invalid_flags_and_budgets_are_rejected_by_both_consumers(
    tmp_path: Path,
    settings: str,
) -> None:
    root = clone(tmp_path)
    (root / "config/services.local.toml").write_text(settings)
    for loader in (default_registry, load_registrations):
        with pytest.raises(ValueError):
            loader(root)


@pytest.mark.parametrize("role", ["yash", "priyanshu"])
def test_fresh_file_store_roles_seed_real_stores_without_docker(
    tmp_path: Path,
    role: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from manage.setup import write_configuration

    root = clone(tmp_path)
    write_configuration(root, "operator", "role-test-password-1234")
    join_team(root, role, PEERS)
    docker = Mock(side_effect=AssertionError("file store role must not call Docker"))
    monkeypatch.setattr("manage.engines._run", docker)
    seed_local(root, default_registry(root), confirmed=True)
    db = root / "var/db"
    if role == "yash":
        assert (db / "anpr.sqlite").is_file()
        assert (db / "theft.sqlite").is_file()
        assert not (db / "morth").exists()
    else:
        assert (db / "morth").is_dir()
        assert not (db / "anpr.sqlite").exists()
        assert not (db / "theft.sqlite").exists()
    docker.assert_not_called()
